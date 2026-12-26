"""Assinaturas: cobranças mensais nas categorias de assinatura (Apple, Claude, celular...).

Cada assinatura vista nos extratos é prevista para continuar todo mês, no mesmo dia e com o último valor,
até ser marcada como cancelada (aba Planejamento -> "Cancelei"). A que cobra uma vez por ano (domínio...) é marcada
com "É anual" e só entra no mês da renovação. As duas marcas ficam em config/assinaturas.yaml.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal

import yaml
from beancount.core.data import Transaction

from app.paths import CONFIG as CONFIG_DIR

CONFIG = CONFIG_DIR / "assinaturas.yaml"
CATEGORIAS = ("Expenses:Fixas:Assinaturas", "Expenses:Fixas:Celular")
SUMIU_DIAS = 62  # sem cobrança há mais que isso: provavelmente já foi cancelada


def _sem(s: str) -> str:
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()


def nome(desc: str) -> str:
    """'PG *LOJA EXEMPLO B' -> 'Loja Exemplo', 'APPLE.COM/BILL' -> 'Apple', 'STREAMING* PLANO SUB' -> 'Streaming Plano'."""
    d = re.sub(r"\(.*?\)", " ", desc)
    d = re.sub(r"^pix enviado\s*-\s*", "", d, flags=re.I)
    d = re.sub(r"^(PG|PAG|IFD|MP|EBN|DL|HTM)\s*\*?\s+", "", d, flags=re.I)
    d = re.sub(r"\bCOM\s+BILL\b", "", d, flags=re.I)
    d = re.sub(r"\.COM(/BILL)?|\bSUB\b|\bB$|\*|\d+", " ", d, flags=re.I)
    d = re.sub(r"\s+", " ", d).strip(" -·")
    return d.title() if d.isupper() or d.islower() else d


RUIDO = {"pg", "pag", "com", "bill", "sub", "ifd", "dl", "mp", "ebn", "htm", "www", "br", "ltda", "sa",
         "pix", "enviado"}  # sem isso, toda assinatura paga por Pix teria a mesma chave


def chave(desc: str) -> str:
    """A marca, igual em qualquer formato de extrato: 'APPLE.COM/BILL', 'APPLE COM BILL' -> 'apple';
    'STREAMING* PLANO SUB', 'STREAMING' -> 'streaming'; 'PG *LOJA EXEMPLO B', 'PG LOJA EXEMPLO B' -> 'loja'."""
    toks = [t for t in re.split(r"[^a-z0-9]+", _sem(desc)) if t and t not in RUIDO and len(t) > 1 and not t.isdigit()]
    return toks[0] if toks else re.sub(r"[^a-z]", "", _sem(desc))[:24]


def _add_month(d: date, k: int = 1) -> date:
    y, m = divmod(d.month - 1 + k, 12)
    y, m = d.year + y, m + 1
    while True:
        try:
            return date(y, m, d.day)
        except ValueError:
            d = d.replace(day=d.day - 1)


def load() -> dict:
    try:
        return yaml.safe_load(CONFIG.read_text()) or {}
    except FileNotFoundError:
        return {}


def save(cfg: dict) -> None:
    CONFIG.write_text("# Assinaturas canceladas (não entram mais na previsão) e anuais (entram só no mês da renovação).\n"
                      "# Editado pela aba Planejamento. Em anuais, \"renova\" (opcional) é a data da próxima renovação.\n"
                      + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=True))


def cancelar(k: str, nome_: str, desde: date) -> None:
    cfg = load()
    cfg.setdefault("canceladas", {})[k] = {"nome": nome_, "desde": desde.isoformat()}
    save(cfg)


def reativar(k: str) -> None:
    cfg = load()
    (cfg.get("canceladas") or {}).pop(k, None)
    save(cfg)


def marcar_anual(k: str, nome_: str, renova: date | None = None) -> None:
    cfg = load()
    cfg.setdefault("anuais", {})[k] = {"nome": nome_, **({"renova": renova.isoformat()} if renova else {})}
    save(cfg)


def marcar_mensal(k: str) -> None:
    cfg = load()
    (cfg.get("anuais") or {}).pop(k, None)
    save(cfg)


def detectar(entries, today: date) -> list[dict]:
    """Todas as assinaturas vistas, com a situação (ativa / cancelada / parada) e a próxima cobrança prevista."""
    cfg = load()
    canceladas, anuais = cfg.get("canceladas") or {}, cfg.get("anuais") or {}
    grupos = defaultdict(list)
    for e in entries:
        if not isinstance(e, Transaction) or e.meta.get("parcela"):
            continue
        for p in e.postings:
            if p.account.startswith(CATEGORIAS) and p.units.number > 0:
                pay = next((q.account for q in e.postings if not q.account.startswith(("Expenses:", "Income:"))), "")
                grupos[chave(e.narration)].append((e.date, p.units.number, p.account, pay, e.narration))
    out = []
    for k, cobr in grupos.items():
        cobr.sort()
        ult_d, ult_v, acc, pay, desc = cobr[-1]
        canc = canceladas.get(k)
        anual = k in anuais
        passo = 12 if anual else 1
        renova = date.fromisoformat(str(anuais[k]["renova"])) if anual and anuais[k].get("renova") else None
        prox = renova if renova and renova > ult_d else _add_month(ult_d, passo)
        while prox <= today:
            prox = _add_month(prox, passo)
        if canc:
            status = "cancelada"
        elif not anual and (today - ult_d).days > SUMIU_DIAS:
            status = "parada"  # não cobra há 2 meses: não prevê, mas não precisa cancelar
        else:
            status = "ativa"
        cobrou_depois = bool(canc and ult_d > date.fromisoformat(canc["desde"]))
        out.append({"key": k, "nome": nome(desc), "desc": desc, "valor": ult_v, "account": acc, "pay": pay,
                    "dia": ult_d.day, "ultima": ult_d, "proxima": prox if status == "ativa" else None,
                    "status": status, "anual": anual, "n": len(cobr), "cancelada_em": canc and canc["desde"],
                    "cobrou_depois": cobrou_depois,
                    "historico": [{"d": d.isoformat(), "v": float(v)} for d, v, *_ in cobr[-6:]]})
    out.sort(key=lambda s: ({"ativa": 0, "parada": 1, "cancelada": 2}[s["status"]], -s["valor"]))
    return out


def cobrancas(subs: list[dict], de: date, ate: date) -> list[dict]:
    """Cobranças previstas das assinaturas ativas entre `de` e `ate` (inclusive)."""
    out = []
    for s in subs:
        if s["status"] != "ativa":
            continue
        if s.get("anual"):
            d = s["proxima"]
            while d <= ate:
                if de <= d:
                    out.append({**s, "date": d})
                d = _add_month(d, 12)
            continue
        d = s["ultima"]
        while d <= ate:
            d = _add_month(d)
            if de <= d <= ate:
                out.append({**s, "date": d})
    return out


def mensal(subs: list[dict]) -> dict:
    """Valor mensal previsto por categoria (só as ativas; a anual entra à parte, no mês da renovação)."""
    tot = defaultdict(Decimal)
    for s in subs:
        if s["status"] == "ativa" and not s.get("anual"):
            tot[s["account"]] += s["valor"]
    return dict(tot)
