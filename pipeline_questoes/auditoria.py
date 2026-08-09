"""Auditoria dos gabaritos: checagem cruzada mecânica e estado da revisão.

A extração é determinística e já foi verificada — o que se audita aqui é se o
gabarito *impresso no PDF de origem* está juridicamente correto. A parte de
julgamento é humana (ou do modelo); este módulo cuida do que dá para provar sem
opinião: questões diferentes que respondem ao MESMO fato legal de formas
incompatíveis.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

CAMPOS_AUDITORIA = [
    "origem",
    "numero",
    "id_questao",
    "veredito",
    "gabarito_atual",
    "gabarito_proposto",
    "justificativa",
    "fonte",
    "aplicado",
]

VEREDITOS = {"ok", "suspeita", "errada"}

#: Temas de fato legal duro: dentro de cada um, duas questões que respondem
#: coisas diferentes sobre o mesmo ponto não podem estar ambas certas.
TEMAS: dict[str, str] = {
    "pontos_por_infracao": r"\bpontos?\b",
    "classificacao_infracao": r"classificad[ao] como|é a infração|constitui (uma )?infração|infração (leve|média|grave|gravíssima)",
    "velocidade": r"velocidade (máxima|mínima)|km/h",
    "prazos": r"\bprazo\b|\b\d+\s*(dias|meses|anos)\b",
    "categorias_habilitacao": r"categoria\s*[“\"']?[A-E]\b",
    "validade_documento": r"validade d[ao]",
    "exame_aptidao": r"exame de aptidão|aptidão física e mental",
}


@dataclass
class Linha:
    origem: str
    numero: int
    id_questao: int | None = None
    veredito: str = ""
    gabarito_atual: str = ""
    gabarito_proposto: str = ""
    justificativa: str = ""
    fonte: str = ""
    aplicado: str = ""

    def to_row(self) -> dict:
        return {c: getattr(self, c) if getattr(self, c) is not None else "" for c in CAMPOS_AUDITORIA}


@dataclass
class Grupo:
    tema: str
    questoes: list[dict] = field(default_factory=list)


def texto_completo(q: dict) -> str:
    return q["enunciado"] + " " + " ".join(q.get(letra) or "" for letra in "abcd")


def agrupar_por_tema(questoes: list[dict]) -> dict[str, Grupo]:
    """Uma questão pode cair em mais de um tema — o cruzamento é por tema."""
    grupos = {nome: Grupo(nome) for nome in TEMAS}
    for q in questoes:
        alvo = texto_completo(q)
        for nome, padrao in TEMAS.items():
            if re.search(padrao, alvo, re.IGNORECASE):
                grupos[nome].questoes.append(q)
    return grupos


def _fatos_numericos(q: dict) -> set[tuple[str, str]]:
    """Extrai pares (unidade, valor) do enunciado + da alternativa correta.

    A ideia é reduzir a questão ao fato que ela afirma: "infração leve vale 3
    pontos" vira ('pontos', '3') junto do contexto 'leve'.
    """
    correta = q.get(q["resposta_correta"]) or ""
    alvo = f"{q['enunciado']} {correta}".lower()

    fatos: set[tuple[str, str]] = set()
    for valor, unidade in re.findall(
        r"(\d+)\s*(pontos?|dias|meses|anos|km/h|kg)", alvo
    ):
        fatos.add((unidade.rstrip("s"), valor))
    for palavra in re.findall(r"\b(leve|médi[ao]|grave|gravíssim[ao])\b", alvo):
        fatos.add(("gravidade", palavra))
    return fatos


def contradicoes_numericas(questoes: list[dict]) -> list[dict]:
    """Questões que citam a mesma gravidade mas atribuem pontuações diferentes.

    É o cruzamento mais confiável: a tabela do art. 259 é fixa (leve 3, média 4,
    grave 5, gravíssima 7), então duas questões sobre a mesma gravidade têm de
    concordar no número de pontos.
    """
    por_gravidade: dict[str, dict[str, list[dict]]] = {}
    for q in questoes:
        fatos = _fatos_numericos(q)
        gravidades = {v for u, v in fatos if u == "gravidade"}
        pontos = {v for u, v in fatos if u == "ponto"}
        if not gravidades or not pontos:
            continue
        for g in gravidades:
            por_gravidade.setdefault(g, {})
            for p in pontos:
                por_gravidade[g].setdefault(p, []).append(q)

    achados = []
    for gravidade, mapa in por_gravidade.items():
        if len(mapa) > 1:
            achados.append({"gravidade": gravidade, "valores": mapa})
    return achados


# ─────────────────────────────────────────────────────────── planilha


def ler_auditoria(caminho: Path) -> list[Linha]:
    if not caminho.exists():
        return []
    with caminho.open(encoding="utf-8-sig", newline="") as fh:
        return [
            Linha(
                origem=r["origem"],
                numero=int(r["numero"]),
                id_questao=int(r["id_questao"]) if r["id_questao"] else None,
                veredito=r["veredito"],
                gabarito_atual=r["gabarito_atual"],
                gabarito_proposto=r["gabarito_proposto"],
                justificativa=r["justificativa"],
                fonte=r["fonte"],
                aplicado=r["aplicado"],
            )
            for r in csv.DictReader(fh)
        ]


def escrever_auditoria(caminho: Path, linhas: list[Linha]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPOS_AUDITORIA)
        w.writeheader()
        w.writerows(linha.to_row() for linha in linhas)


def registrar_vereditos(caminho: Path, vereditos: dict[tuple[str, int], dict]) -> int:
    """Mescla vereditos na planilha existente, preservando o resto.

    Chave é `(origem, numero)`. Escreve o arquivo inteiro a cada lote — 367
    linhas é barato, e assim uma interrupção nunca deixa a planilha truncada.
    """
    linhas = ler_auditoria(caminho)
    indice = {(linha.origem, linha.numero): linha for linha in linhas}

    aplicados = 0
    for chave, dados in vereditos.items():
        linha = indice.get(chave)
        if linha is None:
            continue
        for campo, valor in dados.items():
            if campo in CAMPOS_AUDITORIA:
                setattr(linha, campo, valor)
        aplicados += 1

    escrever_auditoria(caminho, linhas)
    return aplicados


def pendentes_de_aplicar(linhas: list[Linha]) -> list[Linha]:
    """Só entra no banco o que é `errada`, tem fonte, tem letra e não foi aplicado.

    A exigência de `fonte` é bloqueio, não aviso: foi a salvaguarda combinada
    para o modo de aplicação automática.
    """
    return [
        linha
        for linha in linhas
        if linha.veredito == "errada"
        and linha.fonte.strip()
        and linha.gabarito_proposto.strip()
        and linha.gabarito_proposto != linha.gabarito_atual
        and not linha.aplicado.strip()
        and linha.id_questao is not None
    ]


def registrar_em_gabaritos_manuais(
    caminho: Path, linhas: list[Linha], questoes_por_chave: dict[tuple[str, int], dict]
) -> int:
    """Grava as correções aplicadas no arquivo que o normalize.py consome.

    Sem isto, `extract` + `load` num banco limpo reintroduziria o gabarito errado:
    o JSON é o que torna a correção reproduzível a partir do PDF.
    """
    bruto = json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else {}
    antes = {
        (origem, numero)
        for origem, entradas in bruto.items()
        if not origem.startswith("_")
        for numero in entradas
    }

    for linha in linhas:
        entradas = bruto.setdefault(linha.origem, {})
        entradas[str(linha.numero)] = {
            "letra": linha.gabarito_proposto,
            "fonte": linha.fonte,
            "motivo": "correcao",
            "gabarito_do_pdf": linha.gabarito_atual,
        }

    depois = {
        (origem, numero)
        for origem, entradas in bruto.items()
        if not origem.startswith("_")
        for numero in entradas
    }
    # Este arquivo é a única memória das correções: perder uma entrada silenciosamente
    # faria o gabarito errado voltar no próximo `extract`. Falhar alto é melhor.
    perdidas = antes - depois
    if perdidas:
        raise RuntimeError(
            f"registrar_em_gabaritos_manuais perderia {len(perdidas)} entrada(s): {sorted(perdidas)}"
        )

    caminho.write_text(
        json.dumps(bruto, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return len(linhas)