"""Carga das questões extraídas na base do Bibi-Go.

A orquestração (módulo → bancos de 11 → questões → pivô) é a mesma nos dois
transportes; quem muda é só o `Repositorio` por baixo. Ver `repositorio.py`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .models import Questao
from .repositorio import Repositorio, RepositorioPostgres, RepositorioRest, chave

#: Tamanho de bloco que `create-batch.ts` e `generate.ts` assumem no app.
QUESTOES_POR_BANCO = 11


@dataclass(frozen=True)
class Prova:
    origem: str
    numero_modulo: int
    nome_modulo: str
    prefixo_banco: str


PROVAS: tuple[Prova, ...] = (
    Prova("detran", 1, "Prova Detran", "Detran"),
    Prova("prova_geral", 2, "Prova Geral 28", "Prova Geral"),
)


@dataclass
class Relatorio:
    inseridas: int = 0
    ja_existentes: int = 0
    bancos_criados: int = 0
    modulos_criados: int = 0


def abrir_repositorio(raiz: Path, transporte: str, *, dry_run: bool) -> Repositorio:
    load_dotenv(raiz / ".env")

    if transporte == "rest":
        base = os.environ.get("SUPABASE_URL")
        chave_servico = os.environ.get("SUPABASE_SECRET_KEY")
        if not base or not chave_servico:
            raise SystemExit("SUPABASE_URL e SUPABASE_SECRET_KEY são necessárias para --via rest")
        return RepositorioRest(base, chave_servico, simular=dry_run)

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL não encontrada no .env")
    return RepositorioPostgres(url)


def carregar(
    questoes: list[Questao],
    raiz: Path,
    *,
    transporte: str = "postgres",
    dry_run: bool = False,
) -> dict[str, Relatorio]:
    repo = abrir_repositorio(raiz, transporte, dry_run=dry_run)
    relatorios: dict[str, Relatorio] = {}
    concluiu = False

    try:
        _exigir_migracao(repo, questoes)
        existentes = repo.chaves_existentes()
        for prova in PROVAS:
            da_prova = [q for q in questoes if q.origem == prova.origem]
            if da_prova:
                relatorios[prova.origem] = _carregar_prova(repo, prova, da_prova, existentes)
        concluiu = True
    finally:
        repo.finalizar(confirmar=concluiu and not dry_run)

    return relatorios


def _exigir_migracao(repo: Repositorio, questoes: list[Questao]) -> None:
    """Aborta cedo se houver questão incompleta e a migração 001 não tiver rodado.

    Sem isso o erro só apareceria no meio da carga, como um 400 do PostgREST ou
    uma violação de NOT NULL, depois de já ter criado módulos e bancos.
    """
    incompletas = [q for q in questoes if len(q.alternativas) < 4]
    if not incompletas or repo.alternativas_opcionais():
        return

    raise SystemExit(
        f"{len(incompletas)} questões têm menos de 4 alternativas, mas as colunas "
        "`c`/`d` de `questao` ainda são NOT NULL.\n"
        "Aplique migrations/001_relax_alternativas.sql no SQL Editor do Supabase "
        "antes de rodar o load."
    )


def _carregar_prova(
    repo: Repositorio,
    prova: Prova,
    questoes: list[Questao],
    existentes: set[tuple],
) -> Relatorio:
    rel = Relatorio()

    novas: list[Questao] = []
    for q in questoes:
        identidade = chave(q.enunciado, [q.texto_de(letra) for letra in "abcd"])
        if identidade in existentes:
            rel.ja_existentes += 1
            continue
        existentes.add(identidade)
        novas.append(q)

    if not novas:
        return rel

    id_modulo, criou_modulo = repo.obter_modulo(prova.numero_modulo, prova.nome_modulo)
    rel.modulos_criados += int(criou_modulo)

    for inicio in range(0, len(novas), QUESTOES_POR_BANCO):
        bloco = novas[inicio : inicio + QUESTOES_POR_BANCO]
        nome_banco = f"{prova.prefixo_banco} — Bloco {inicio // QUESTOES_POR_BANCO + 1:02d}"

        id_banco = repo.obter_banco(id_modulo, nome_banco)
        rel.bancos_criados += 1

        ids = repo.inserir_questoes(bloco)
        repo.vincular(id_banco, ids)
        rel.inseridas += len(ids)

    return rel
