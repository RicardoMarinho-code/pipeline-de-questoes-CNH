"""Linha de comando do pipeline: extract | images | load | all."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import auditoria, extract_detran, extract_geral, images, load, normalize
from .models import Questao
from .repositorio import chave as auditoria_chave

RAIZ = Path(__file__).resolve().parents[2]
DADOS = RAIZ / "data"
ARQ_QUESTOES = DADOS / "questoes.json"
ARQ_REVISAO = DADOS / "revisao.csv"
ARQ_RELATORIO_IMAGENS = DADOS / "relatorio_imagens.csv"
DIR_IMAGENS = DADOS / "imagens"
ARQ_AUDITORIA = DADOS / "auditoria.csv"
DIR_LOTES = DADOS / "auditoria-lotes"
ARQ_GABARITOS_MANUAIS = RAIZ / normalize.ARQ_GABARITOS_MANUAIS

QUESTOES_POR_LOTE = 25

FONTES = (
    (extract_detran, "147943605-Prova-Detran-Com-Gabarito.pdf"),
    (extract_geral, "630151751-28-PROVA-GERAL-pdf.pdf"),
)


def _extrair_tudo() -> tuple[list[Questao], list[Questao]]:
    aprovadas: list[Questao] = []
    revisao: list[Questao] = []

    for modulo, nome_pdf in FONTES:
        caminho = RAIZ / nome_pdf
        if not caminho.exists():
            raise SystemExit(f"PDF não encontrado: {caminho}")

        cruas = modulo.extrair(caminho)
        resultado = normalize.normalizar(cruas, normalize.carregar_gabaritos_manuais(RAIZ))

        print(f"[{modulo.ORIGEM}] {nome_pdf}")
        print(f"  questões lidas       : {len(cruas)}")
        for chave, valor in sorted(resultado.stats.items()):
            print(f"  {chave:<21}: {valor}")
        print(f"  aprovadas            : {len(resultado.aprovadas)}")
        print(f"  para revisão         : {len(resultado.revisao)}")
        print(f"  duplicadas descartadas: {len(resultado.duplicadas)}")
        dist = Counter(len(q.alternativas) for q in resultado.aprovadas)
        print(f"  alternativas por questão: {dict(sorted(dist.items()))}")
        print(f"  dependem de imagem   : {sum(1 for q in resultado.aprovadas if q.depende_imagem)}")

        aprovadas.extend(resultado.aprovadas)
        revisao.extend(resultado.revisao + resultado.duplicadas)

    return aprovadas, revisao


def _gravar_saidas(aprovadas: list[Questao], revisao: list[Questao]) -> None:
    DADOS.mkdir(parents=True, exist_ok=True)

    ARQ_QUESTOES.write_text(
        json.dumps([q.to_dict() for q in aprovadas], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    with ARQ_REVISAO.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["origem", "numero", "pagina", "motivo", "enunciado", "a", "b", "c", "d"],
        )
        writer.writeheader()
        for q in revisao:
            writer.writerow(
                {
                    "origem": q.origem,
                    "numero": q.numero,
                    "pagina": q.pagina,
                    "motivo": q.motivo_revisao or "",
                    "enunciado": q.enunciado,
                    **{letra: q.texto_de(letra) or "" for letra in "abcd"},
                }
            )


def _carregar_json() -> list[Questao]:
    """Reconstrói as questões aprovadas a partir do JSON já gerado."""
    if not ARQ_QUESTOES.exists():
        raise SystemExit(f"{ARQ_QUESTOES} não existe — rode `extract` antes.")

    from .models import Alternativa

    questoes: list[Questao] = []
    for item in json.loads(ARQ_QUESTOES.read_text(encoding="utf-8")):
        q = Questao(
            origem=item["origem"],
            numero=item["numero"],
            pagina=item["pagina"],
            enunciado=item["enunciado"],
        )
        for letra in "abcd":
            if item.get(letra):
                q.alternativas.append(
                    Alternativa(
                        letra=letra,
                        texto=item[letra],
                        correta=letra == item["resposta_correta"],
                    )
                )
        questoes.append(q)
    return questoes


def cmd_extract(_args) -> None:
    aprovadas, revisao = _extrair_tudo()
    _gravar_saidas(aprovadas, revisao)
    print(f"\ntotal aprovado: {len(aprovadas)} → {ARQ_QUESTOES.relative_to(RAIZ)}")
    print(f"para revisão  : {len(revisao)} → {ARQ_REVISAO.relative_to(RAIZ)}")


def cmd_images(_args) -> None:
    questoes = _carregar_json()
    extraidas: list[images.ImagemExtraida] = []
    for modulo, nome_pdf in FONTES:
        extraidas.extend(images.extrair_imagens(RAIZ / nome_pdf, modulo.ORIGEM, DIR_IMAGENS))

    resumo = images.escrever_relatorio(ARQ_RELATORIO_IMAGENS, questoes, extraidas, RAIZ)
    print(f"imagens salvas          : {resumo['imagens']} → {DIR_IMAGENS.relative_to(RAIZ)}")
    print(f"questões com imagem     : {resumo['questoes_com_imagem']}")
    print(f"imagens sem questão     : {resumo['imagens_orfas']}")
    print(f"relatório               : {ARQ_RELATORIO_IMAGENS.relative_to(RAIZ)}")


def cmd_load(args) -> None:
    questoes = _carregar_json()
    print(f"questões a considerar: {len(questoes)} (via {args.via})")
    if args.dry_run:
        aviso = (
            "nada será enviado à API"
            if args.via == "rest"
            else "a transação será revertida ao final"
        )
        print(f"modo dry-run: {aviso}.\n")

    relatorios = load.carregar(questoes, RAIZ, transporte=args.via, dry_run=args.dry_run)

    total = 0
    for origem, rel in relatorios.items():
        print(
            f"[{origem}] inseridas={rel.inseridas} já_existentes={rel.ja_existentes} "
            f"módulos_criados={rel.modulos_criados} bancos_criados={rel.bancos_criados}"
        )
        total += rel.inseridas
    print(f"\ntotal inserido: {total}{' (revertido)' if args.dry_run else ''}")


def _questoes_do_json() -> list[dict]:
    if not ARQ_QUESTOES.exists():
        raise SystemExit(f"{ARQ_QUESTOES} não existe — rode `extract` antes.")
    return json.loads(ARQ_QUESTOES.read_text(encoding="utf-8"))


def cmd_audit_preparar(args) -> None:
    questoes = _questoes_do_json()
    repo = load.abrir_repositorio(RAIZ, args.via, dry_run=True)
    try:
        no_banco = repo.questoes_existentes()
    finally:
        repo.finalizar(confirmar=False)

    # Casa JSON ↔ banco por conteúdo: a tabela `questao` não guarda origem/número.
    por_chave = {
        auditoria_chave(q["enunciado"], [q.get(letra) for letra in "abcd"]): q
        for q in no_banco
    }

    linhas: list[auditoria.Linha] = []
    sem_par = 0
    for q in questoes:
        k = auditoria_chave(q["enunciado"], [q.get(letra) for letra in "abcd"])
        alvo = por_chave.get(k)
        if alvo is None:
            sem_par += 1
        linhas.append(
            auditoria.Linha(
                origem=q["origem"],
                numero=q["numero"],
                id_questao=alvo["id_questao"] if alvo else None,
                gabarito_atual=q["resposta_correta"],
            )
        )

    auditoria.escrever_auditoria(ARQ_AUDITORIA, linhas)

    DIR_LOTES.mkdir(parents=True, exist_ok=True)
    for antigo in DIR_LOTES.glob("lote-*.json"):
        antigo.unlink()
    for indice in range(0, len(questoes), QUESTOES_POR_LOTE):
        bloco = questoes[indice : indice + QUESTOES_POR_LOTE]
        numero = indice // QUESTOES_POR_LOTE + 1
        (DIR_LOTES / f"lote-{numero:02d}.json").write_text(
            json.dumps(bloco, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    lotes = len(list(DIR_LOTES.glob("lote-*.json")))
    print(f"questões        : {len(questoes)}")
    print(f"sem par no banco: {sem_par}")
    print(f"lotes           : {lotes} → {DIR_LOTES.relative_to(RAIZ)}")
    print(f"planilha        : {ARQ_AUDITORIA.relative_to(RAIZ)}")

    print("\n--- checagem cruzada mecânica ---")
    grupos = auditoria.agrupar_por_tema(no_banco)
    for nome, grupo in grupos.items():
        print(f"  {nome:24} {len(grupo.questoes)} questões")
    achados = auditoria.contradicoes_numericas(no_banco)
    if not achados:
        print("  nenhuma contradição de pontuação entre questões")
    for achado in achados:
        print(f"  CONTRADIÇÃO em '{achado['gravidade']}':")
        for pontos, qs in achado["valores"].items():
            ids = ", ".join(str(q["id_questao"]) for q in qs)
            print(f"     {pontos} pontos → ids {ids}")


def cmd_audit_aplicar(args) -> None:
    linhas = auditoria.ler_auditoria(ARQ_AUDITORIA)
    if not linhas:
        raise SystemExit(f"{ARQ_AUDITORIA} vazio — rode `audit-preparar` antes.")

    vereditos = Counter(linha.veredito or "(em branco)" for linha in linhas)
    print("vereditos:", dict(sorted(vereditos.items())))

    pendentes = auditoria.pendentes_de_aplicar(linhas)
    bloqueadas = [
        linha
        for linha in linhas
        if linha.veredito == "errada" and not linha.fonte.strip()
    ]
    print(f"a aplicar : {len(pendentes)}")
    if bloqueadas:
        print(f"BLOQUEADAS: {len(pendentes and bloqueadas)} marcadas 'errada' sem fonte — não entram")
        for linha in bloqueadas[:10]:
            print(f"   {linha.origem} Q{linha.numero}")

    for linha in pendentes:
        print(
            f"   {linha.origem} Q{linha.numero} (id={linha.id_questao}): "
            f"{linha.gabarito_atual} → {linha.gabarito_proposto}"
        )

    if args.dry_run:
        print("\nmodo dry-run: nada foi gravado.")
        return
    if not pendentes:
        print("\nnada a aplicar.")
        return

    repo = load.abrir_repositorio(RAIZ, args.via, dry_run=False)
    concluiu = False
    try:
        for linha in pendentes:
            repo.atualizar_gabarito(linha.id_questao, linha.gabarito_proposto)
            linha.aplicado = datetime.now().isoformat(timespec="seconds")
        concluiu = True
    finally:
        repo.finalizar(confirmar=concluiu)

    auditoria.escrever_auditoria(ARQ_AUDITORIA, linhas)
    questoes_por_chave = {(q["origem"], q["numero"]): q for q in _questoes_do_json()}
    auditoria.registrar_em_gabaritos_manuais(
        ARQ_GABARITOS_MANUAIS, pendentes, questoes_por_chave
    )

    print(f"\naplicadas: {len(pendentes)}")
    print(f"registradas em {ARQ_GABARITOS_MANUAIS.relative_to(RAIZ)} (reprodutível do PDF)")


def cmd_all(args) -> None:
    cmd_extract(args)
    print()
    cmd_images(args)
    print()
    cmd_load(args)


def main(argv: list[str] | None = None) -> int:
    # O console do Windows abre em cp1252 e engasga com acento e seta.
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="pipeline_questoes", description=__doc__)
    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("extract", help="lê os PDFs e gera questoes.json + revisao.csv").set_defaults(
        func=cmd_extract
    )
    sub.add_parser("images", help="extrai as imagens e gera relatorio_imagens.csv").set_defaults(
        func=cmd_images
    )

    p_load = sub.add_parser("load", help="insere as questões no Postgres")
    p_load.set_defaults(func=cmd_load)

    p_all = sub.add_parser("all", help="extract + images + load")
    p_all.set_defaults(func=cmd_all)

    p_prep = sub.add_parser(
        "audit-preparar",
        help="monta os lotes de auditoria + auditoria.csv e roda a checagem cruzada",
    )
    p_prep.set_defaults(func=cmd_audit_preparar)

    p_apl = sub.add_parser(
        "audit-aplicar",
        help="aplica no banco as linhas 'errada' que tenham fonte preenchida",
    )
    p_apl.set_defaults(func=cmd_audit_aplicar)

    # --dry-run e --via vêm do laço abaixo, comuns a todos que falam com o banco.
    for p in (p_load, p_all, p_prep, p_apl):
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="simula a carga sem gravar nada",
        )
        p.add_argument(
            "--via",
            choices=("postgres", "rest"),
            default="postgres",
            help="postgres: DATABASE_URL, com transação por prova (padrão). "
            "rest: API PostgREST com SUPABASE_SECRET_KEY, sem transação entre requisições",
        )

    args = parser.parse_args(argv)
    if not hasattr(args, "dry_run"):
        args.dry_run = False
    if not hasattr(args, "via"):
        args.via = "postgres"
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
