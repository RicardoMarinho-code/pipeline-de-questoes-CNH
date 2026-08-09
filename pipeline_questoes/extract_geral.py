"""Extrator do PDF `630151751-28-PROVA-GERAL-pdf.pdf`.

Duas dificuldades específicas deste arquivo:

* A página é diagramada em **duas colunas**. Lido na ordem natural, o texto
  intercala a questão 1 com a 10, a 2 com a 11 e assim por diante. É preciso
  reagrupar por coluna antes de parsear.
* O gabarito é uma linha corrida no rodapé (`1B, 2A, 3B, ...`) que **atravessa
  as duas colunas**. Lida com o mesmo split das questões, ela vem truncada na
  metade — por isso é reconstruída à parte, em largura total.
"""

from __future__ import annotations

import re
from pathlib import Path

from .models import Alternativa, Questao
from .pdf_text import Chunk, ler_chunks

ORIGEM = "prova_geral"

#: Divisor entre a coluna esquerda e a direita (página de 595pt de largura).
X_DIVISOR = 300.0

#: Tolerância para considerar que dois trechos estão na mesma linha.
TOL_LINHA = 1.5

RE_NUM = re.compile(r"^(\d{1,2})\)\s*")
RE_ALT = re.compile(r"^([A-D])\)\s*")
RE_PAR_GABARITO = re.compile(r"(\d{1,2})\s*([A-D])\b")

#: Número da página, impresso solto no topo ("28"). Sem isso ele entra como
#: continuação da última alternativa da coluna.
RE_NUMERO_PAGINA = re.compile(r"^\d{1,3}$")

#: Uma linha só é considerada gabarito se tiver muitos pares — evita casar
#: com trechos como "80 km/h A) ..." no meio de uma questão.
MIN_PARES_GABARITO = 5


def _coluna(chunk: Chunk) -> int:
    return 0 if chunk.x < X_DIVISOR else 1


def _visivel(chunk: Chunk) -> bool:
    """Descarta trechos ancorados na origem da página.

    O arquivo carrega dois restos de revisão (`' ouve'`, `' , houve'`) desenhados
    em x=0,y=0. Como ordenamos por -y, eles caem no fim da coluna esquerda e
    entrariam como continuação da última alternativa da questão 09.
    """
    return chunk.x > 1 or chunk.y > 1


def _agrupar_em_linhas(chunks: list[Chunk], *, por_coluna: bool) -> list[tuple[int, str]]:
    """Reconstrói linhas `(pagina, texto)` a partir dos trechos soltos.

    Com `por_coluna=True` cada coluna é lida inteira antes da seguinte (ordem de
    leitura das questões). Com `False` a linha atravessa a página toda, que é
    como o rodapé de gabarito foi diagramado.
    """

    def ordem(c: Chunk) -> tuple:
        col = _coluna(c) if por_coluna else 0
        return (c.pagina, col, -round(c.y, 1), c.x)

    linhas: list[list] = []
    anterior: tuple[int, int] | None = None
    y_anterior: float | None = None

    for c in sorted((c for c in chunks if _visivel(c)), key=ordem):
        grupo = (c.pagina, _coluna(c) if por_coluna else 0)
        if (
            anterior is None
            or grupo != anterior
            or y_anterior is None
            or abs(c.y - y_anterior) > TOL_LINHA
        ):
            linhas.append([c.pagina, ""])
        linhas[-1][1] += c.texto
        anterior, y_anterior = grupo, c.y

    return [(pagina, re.sub(r"\s+", " ", texto).strip()) for pagina, texto in linhas]


def _eh_linha_de_gabarito(linha: str) -> bool:
    return len(RE_PAR_GABARITO.findall(linha)) >= MIN_PARES_GABARITO


def _ler_gabarito(chunks: list[Chunk]) -> dict[int, str]:
    """Lê o rodapé `1B, 2A, 3B, ...` em largura total."""
    gabarito: dict[int, str] = {}
    for _pagina, linha in _agrupar_em_linhas(chunks, por_coluna=False):
        if _eh_linha_de_gabarito(linha):
            for numero, letra in RE_PAR_GABARITO.findall(linha):
                gabarito[int(numero)] = letra.lower()
    return gabarito


def extrair(caminho: Path | str) -> list[Questao]:
    chunks = ler_chunks(caminho)
    gabarito = _ler_gabarito(chunks)

    questoes: list[Questao] = []
    atual: Questao | None = None

    for pagina, linha in _agrupar_em_linhas(chunks, por_coluna=True):
        # O rodapé de gabarito atravessa as duas colunas, então em modo coluna ele
        # aparece partido em dois pedaços — cada um cairia como continuação da
        # última alternativa da sua coluna.
        if not linha or _eh_linha_de_gabarito(linha) or RE_NUMERO_PAGINA.match(linha):
            continue

        m = RE_NUM.match(linha)
        if m:
            atual = Questao(origem=ORIGEM, numero=int(m.group(1)), pagina=pagina)
            atual.gabarito_externo = gabarito.get(atual.numero)
            questoes.append(atual)
            resto = linha[m.end() :].strip()
            if resto:
                atual.enunciado = resto
            continue

        if atual is None:
            continue

        m = RE_ALT.match(linha)
        if m:
            atual.alternativas.append(
                Alternativa(letra=m.group(1).lower(), texto=linha[m.end() :].strip())
            )
            continue

        # Continuação da linha anterior.
        if atual.alternativas:
            alvo = atual.alternativas[-1]
            alvo.texto = f"{alvo.texto} {linha}".strip()
        else:
            atual.enunciado = f"{atual.enunciado} {linha}".strip()

    _aplicar_gabarito(questoes)
    return questoes


def _aplicar_gabarito(questoes: list[Questao]) -> None:
    for q in questoes:
        if not q.gabarito_externo:
            continue
        for alt in q.alternativas:
            alt.correta = alt.letra == q.gabarito_externo
