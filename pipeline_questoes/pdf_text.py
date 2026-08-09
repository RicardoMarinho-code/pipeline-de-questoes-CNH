"""Leitura de PDF preservando fonte e coordenadas de cada trecho de texto.

Os dois extratores dependem de informação que `extract_text()` puro descarta:
o Detran marca o gabarito trocando o subset de fonte, e o Prova Geral é
diagramado em duas colunas que só se separam pela coordenada x.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader


@dataclass(frozen=True)
class Chunk:
    """Um trecho de texto desenhado pelo PDF, com sua fonte e posição."""

    pagina: int
    fonte: str
    x: float
    y: float
    texto: str


def ler_chunks(caminho: Path | str) -> list[Chunk]:
    """Extrai todos os trechos de texto do PDF, na ordem em que são desenhados."""
    reader = PdfReader(str(caminho))
    chunks: list[Chunk] = []

    for pagina, page in enumerate(reader.pages):

        def visitor(texto, cm, tm, font_dict, font_size, _pagina=pagina):
            if not texto or not texto.strip():
                return
            fonte = ""
            if hasattr(font_dict, "get"):
                fonte = str(font_dict.get("/BaseFont") or "")
            chunks.append(Chunk(_pagina, fonte, tm[4], tm[5], texto))

        page.extract_text(visitor_text=visitor)

    return chunks


def contar_paginas(caminho: Path | str) -> int:
    return len(PdfReader(str(caminho)).pages)
