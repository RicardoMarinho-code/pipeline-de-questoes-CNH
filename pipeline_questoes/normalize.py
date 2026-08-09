"""Reparo e triagem das questões cruas devolvidas pelos extratores.

Os defeitos tratados aqui são do PDF de origem, não da extração: o documento do
Detran imprime marcadores de alternativa sem texto ao lado e deixa respostas
longas quebrarem linha por cima do marcador seguinte.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .models import LETRAS, Questao

MIN_ALTERNATIVAS = 2

#: Gabaritos resolvidos à mão, para as questões cuja marcação em negrito saiu
#: errada na impressão do PDF. Cada entrada carrega a base legal — ver o arquivo.
ARQ_GABARITOS_MANUAIS = "gabaritos_manuais.json"


def carregar_gabaritos_manuais(raiz: Path) -> dict[str, dict[int, str]]:
    """Lê `gabaritos_manuais.json` como `{origem: {numero: letra}}`."""
    caminho = raiz / ARQ_GABARITOS_MANUAIS
    if not caminho.exists():
        return {}

    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    return {
        origem: {int(num): dados["letra"] for num, dados in entradas.items()}
        for origem, entradas in bruto.items()
        if not origem.startswith("_")
    }


@dataclass
class Resultado:
    aprovadas: list[Questao]
    revisao: list[Questao]
    duplicadas: list[Questao]
    stats: Counter


def normalizar(
    questoes: list[Questao], gabaritos_manuais: dict[str, dict[int, str]] | None = None
) -> Resultado:
    stats: Counter = Counter()
    manuais = gabaritos_manuais or {}

    for q in questoes:
        q.enunciado = re.sub(r"\s+", " ", q.enunciado).strip()
        for alt in q.alternativas:
            alt.texto = re.sub(r"\s+", " ", alt.texto).strip()

        q.alternativas = _fundir_continuacoes(q, stats)
        q.alternativas = _compactar(q, stats)

        # Depois da compactação, porque a letra do arquivo se refere às letras
        # já reatribuídas — não às do PDF, que podem ter buracos.
        letra = manuais.get(q.origem, {}).get(q.numero)
        if letra:
            _aplicar_gabarito_manual(q, letra, stats)

    aprovadas: list[Questao] = []
    revisao: list[Questao] = []
    duplicadas: list[Questao] = []
    vistas: set = set()

    for q in questoes:
        motivo = _motivo_revisao(q)
        if motivo:
            q.motivo_revisao = motivo
            revisao.append(q)
            continue

        chave = q.chave_dedupe()
        if chave in vistas:
            q.motivo_revisao = "duplicada"
            duplicadas.append(q)
            stats["duplicadas"] += 1
            continue

        vistas.add(chave)
        aprovadas.append(q)

    return Resultado(aprovadas, revisao, duplicadas, stats)


def _aplicar_gabarito_manual(q: Questao, letra: str, stats: Counter) -> None:
    """Sobrescreve o gabarito lido do negrito pelo resolvido à mão.

    Limpa TODAS as marcações antes de marcar a certa: os casos que chegam aqui
    são justamente aqueles em que o PDF marcou nenhuma ou várias.
    """
    if letra not in {alt.letra for alt in q.alternativas}:
        stats["gabarito_manual_invalido"] += 1
        return

    for alt in q.alternativas:
        alt.correta = alt.letra == letra
    stats["gabarito_manual_aplicado"] += 1


def _fundir_continuacoes(q: Questao, stats: Counter) -> list:
    """Junta a alternativa que na verdade é a quebra de linha da anterior.

    Ex.: na questão 240 o PDF quebra "Falta de coordenação motora e olhos
    avermelhados" em `(c)` + `(d)`. A continuação se reconhece por começar em
    minúscula e herdar o mesmo estado de negrito da alternativa anterior — no
    documento toda resposta legítima começa com maiúscula.
    """
    fundidas: list = []
    for alt in q.alternativas:
        anterior = fundidas[-1] if fundidas else None
        continuacao = (
            anterior is not None
            and anterior.texto
            and alt.texto
            and alt.texto[0].islower()
            and alt.correta == anterior.correta
        )
        if continuacao:
            anterior.texto = f"{anterior.texto} {alt.texto}".strip()
            stats["continuacoes_fundidas"] += 1
        else:
            fundidas.append(alt)
    return fundidas


def _compactar(q: Questao, stats: Counter) -> list:
    """Remove alternativas sem texto e reatribui as letras em sequência.

    Sem isso uma questão com `b)` em branco viraria `a`, NULL, `c`, `d` — um
    buraco no meio. Compactando, as letras presentes são sempre um prefixo de
    `a,b,c,d`, e a resposta correta acompanha o remapeamento.
    """
    preenchidas = [alt for alt in q.alternativas if alt.texto]
    stats["alternativas_vazias_descartadas"] += len(q.alternativas) - len(preenchidas)

    for indice, alt in enumerate(preenchidas):
        alt.letra = LETRAS[indice] if indice < len(LETRAS) else "?"
    return preenchidas


def _motivo_revisao(q: Questao) -> str | None:
    if not q.enunciado:
        return "enunciado vazio"
    if len(q.alternativas) < MIN_ALTERNATIVAS:
        return f"apenas {len(q.alternativas)} alternativa(s)"
    if any(alt.letra == "?" for alt in q.alternativas):
        return f"{len(q.alternativas)} alternativas (mais que a,b,c,d)"

    marcadas = q.corretas
    if len(marcadas) != 1:
        return f"gabarito ilegível (alternativas marcadas: {marcadas or 'nenhuma'})"
    return None
