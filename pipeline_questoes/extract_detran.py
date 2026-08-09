"""Extrator do PDF `147943605-Prova-Detran-Com-Gabarito.pdf`.

O documento não imprime nenhuma lista de gabarito: a alternativa correta é
desenhada com um subset de fonte diferente (negrito) do usado no resto do texto.
É esse contraste de fonte que reconstrói o gabarito das 341 questões.
"""

from __future__ import annotations

import re
from pathlib import Path

from .models import Alternativa, Questao
from .pdf_text import Chunk, ler_chunks

ORIGEM = "detran"

#: Subset de fonte usado só na alternativa correta. O corpo do texto usa `/OEACLU+Calibri`.
FONTE_GABARITO = "/TPFAOO+Calibri"

#: Marcadores no início do que sobrou do chunk. O PDF alterna entre `a)`, `(a)` e `A)`.
RE_NUM = re.compile(r"^\s*(\d{1,3})\)\s*")
RE_ALT = re.compile(r"^\s*\(?([a-dA-D])\)\s*")

#: Marcador embutido no meio do texto — acontece em 2 pontos do documento
#: (ex.: o chunk `'321)        Nossa vida em sociedade...'`).
RE_MARCADOR_EMBUTIDO = re.compile(r"\s\(?[a-dA-D]\)\s|\s\d{1,3}\)\s")


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip()


def extrair(caminho: Path | str) -> list[Questao]:
    """Lê o PDF e devolve as questões na ordem de ocorrência, ainda sem normalizar.

    A lista é indexada por ordem, não por número: a numeração do documento pula
    (300 → 321) e repete, então um dict por número perderia questões.
    """
    return _montar(ler_chunks(caminho))


def _montar(chunks: list[Chunk]) -> list[Questao]:
    questoes: list[Questao] = []
    atual: Questao | None = None

    for chunk in chunks:
        negrito = chunk.fonte == FONTE_GABARITO
        resto = _normalizar(chunk.texto)

        while resto:
            m = RE_NUM.match(resto)
            if m:
                atual = Questao(origem=ORIGEM, numero=int(m.group(1)), pagina=chunk.pagina)
                questoes.append(atual)
                resto = resto[m.end() :]
                continue

            m = RE_ALT.match(resto)
            if m and atual is not None:
                atual.alternativas.append(
                    Alternativa(letra=m.group(1).lower(), texto="", correta=negrito)
                )
                resto = resto[m.end() :]
                continue

            # Texto comum: consome até o próximo marcador embutido, se houver.
            corte = len(resto)
            embutido = RE_MARCADOR_EMBUTIDO.search(resto)
            if embutido:
                corte = embutido.start()
            trecho, resto = resto[:corte].strip(), resto[corte:].lstrip()

            if not trecho:
                break
            if atual is None:
                continue

            if atual.alternativas:
                alvo = atual.alternativas[-1]
                alvo.texto = f"{alvo.texto} {trecho}".strip()
                if negrito:
                    alvo.correta = True
            else:
                atual.enunciado = f"{atual.enunciado} {trecho}".strip()

    return questoes
