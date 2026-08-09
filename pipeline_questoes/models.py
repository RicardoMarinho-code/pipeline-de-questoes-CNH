"""Estruturas de dados compartilhadas pelos extratores."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

LETRAS = "abcd"

#: Enunciados que só fazem sentido junto com a imagem impressa ao lado no PDF.
RE_DEPENDE_IMAGEM = re.compile(
    r"figura|imagem|abaixo|ao lado|à direita|acima|ilustrad", re.IGNORECASE
)


@dataclass
class Alternativa:
    letra: str
    texto: str
    #: No PDF do Detran a alternativa correta é a que vem em negrito.
    correta: bool = False


@dataclass
class Questao:
    origem: str
    numero: int
    pagina: int
    enunciado: str = ""
    alternativas: list[Alternativa] = field(default_factory=list)
    #: Preenchido pelos extratores que têm gabarito em texto (Prova Geral).
    gabarito_externo: str | None = None
    #: Motivo pelo qual a questão foi mandada para revisão manual; None = aprovada.
    motivo_revisao: str | None = None

    @property
    def corretas(self) -> list[str]:
        return [a.letra for a in self.alternativas if a.correta]

    @property
    def resposta_correta(self) -> str | None:
        marcadas = self.corretas
        return marcadas[0] if len(marcadas) == 1 else None

    @property
    def depende_imagem(self) -> bool:
        return bool(RE_DEPENDE_IMAGEM.search(self.enunciado))

    def texto_de(self, letra: str) -> str | None:
        """Texto da alternativa, ou None quando a questão não tem essa letra."""
        for a in self.alternativas:
            if a.letra == letra:
                return a.texto
        return None

    def chave_dedupe(self) -> tuple[str, tuple[str, ...]]:
        """Identidade da questão para deduplicação.

        Inclui as alternativas de propósito: 13 questões do Detran repetem o enunciado
        "A mensagem contida na placa à direita é:" com alternativas diferentes, e
        deduplicar só pelo enunciado colapsaria todas elas em uma.
        """
        norm = lambda s: re.sub(r"\W+", "", s.lower())  # noqa: E731
        return norm(self.enunciado), tuple(norm(a.texto) for a in self.alternativas)

    def to_dict(self) -> dict[str, Any]:
        return {
            "origem": self.origem,
            "numero": self.numero,
            "pagina": self.pagina,
            "enunciado": self.enunciado,
            "a": self.texto_de("a"),
            "b": self.texto_de("b"),
            "c": self.texto_de("c"),
            "d": self.texto_de("d"),
            "resposta_correta": self.resposta_correta,
            "qtd_alternativas": len(self.alternativas),
            "depende_imagem": self.depende_imagem,
        }
