"""Extração das imagens embutidas nos PDFs.

A tabela `questao` não tem coluna de imagem, então nada disso vai para o banco.
O objetivo é gerar um mapa questão → arquivo para as questões que citam uma
figura no enunciado (ex.: "A mensagem contida na placa à direita é:"), que sem
a imagem ficam impossíveis de responder e precisam de revisão manual.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from .models import Questao


@dataclass
class ImagemExtraida:
    origem: str
    pagina: int
    arquivo: Path


def extrair_imagens(caminho: Path | str, origem: str, destino: Path) -> list[ImagemExtraida]:
    """Salva cada imagem embutida em `destino` e devolve o índice do que foi salvo."""
    destino.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(str(caminho))
    extraidas: list[ImagemExtraida] = []

    for pagina, page in enumerate(reader.pages):
        for indice, imagem in enumerate(page.images):
            sufixo = Path(imagem.name).suffix or ".png"
            arquivo = destino / f"{origem}_p{pagina:02d}_{indice}{sufixo}"
            arquivo.write_bytes(imagem.data)
            extraidas.append(ImagemExtraida(origem, pagina, arquivo))

    return extraidas


def escrever_relatorio(
    caminho_csv: Path,
    questoes: list[Questao],
    imagens: list[ImagemExtraida],
    raiz: Path,
) -> dict[str, int]:
    """Cruza questões que dependem de imagem com as imagens da mesma página."""
    por_pagina: dict[tuple[str, int], list[ImagemExtraida]] = {}
    for img in imagens:
        por_pagina.setdefault((img.origem, img.pagina), []).append(img)

    usadas: set[Path] = set()
    linhas: list[dict] = []

    for q in questoes:
        if not q.depende_imagem:
            continue
        candidatas = por_pagina.get((q.origem, q.pagina), [])
        usadas.update(img.arquivo for img in candidatas)
        linhas.append(
            {
                "origem": q.origem,
                "numero": q.numero,
                "pagina": q.pagina,
                "enunciado": q.enunciado,
                "arquivos": ";".join(
                    str(img.arquivo.relative_to(raiz)) for img in candidatas
                ),
                "situacao": "sem imagem na página" if not candidatas else "ok",
            }
        )

    # Imagens que não casaram com nenhuma questão sinalizada — listadas para não
    # sumirem silenciosamente da revisão.
    for img in imagens:
        if img.arquivo in usadas:
            continue
        linhas.append(
            {
                "origem": img.origem,
                "numero": "",
                "pagina": img.pagina,
                "enunciado": "",
                "arquivos": str(img.arquivo.relative_to(raiz)),
                "situacao": "imagem sem questão associada",
            }
        )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    with caminho_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["origem", "numero", "pagina", "enunciado", "arquivos", "situacao"]
        )
        writer.writeheader()
        writer.writerows(linhas)

    return {
        "imagens": len(imagens),
        "questoes_com_imagem": sum(1 for linha in linhas if linha["numero"] != ""),
        "imagens_orfas": sum(
            1 for linha in linhas if linha["situacao"] == "imagem sem questão associada"
        ),
    }
