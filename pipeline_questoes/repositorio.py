"""Os dois caminhos de escrita no banco, atrás da mesma interface.

`RepositorioPostgres` fala direto com o Postgres e tem transação de verdade —
é o caminho preferido. `RepositorioRest` usa a API PostgREST do Supabase com a
chave de serviço, e serve quando a senha do banco não está disponível; cada
requisição é sua própria transação, então uma falha no meio deixa carga parcial.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Protocol
from urllib.parse import unquote

import psycopg

from .models import Questao

MATERIA_PADRAO = "Legislação de Trânsito"
DIFICULDADE_PADRAO = "Médio"
TIPO_PADRAO = "premium"

#: Colunas de `questao` na ordem usada pelos dois backends.
COLUNAS = ("enunciado", "a", "b", "c", "d", "resposta_correta", "explicacao", "materia", "dificuldade", "tipo")


def chave(enunciado: str, alternativas: list[str | None]) -> tuple:
    norm = lambda s: re.sub(r"\W+", "", (s or "").lower())  # noqa: E731
    return norm(enunciado), tuple(norm(a) for a in alternativas if a)


def linha_de(q: Questao) -> dict:
    return {
        "enunciado": q.enunciado,
        "a": q.texto_de("a"),
        "b": q.texto_de("b"),
        "c": q.texto_de("c"),
        "d": q.texto_de("d"),
        "resposta_correta": q.resposta_correta,
        "explicacao": None,
        "materia": MATERIA_PADRAO,
        "dificuldade": DIFICULDADE_PADRAO,
        "tipo": TIPO_PADRAO,
    }


class Repositorio(Protocol):
    def alternativas_opcionais(self) -> bool:
        """True quando `migrations/001` já rodou e `c`/`d` aceitam NULL."""
        ...

    def chaves_existentes(self) -> set[tuple]: ...

    def questoes_existentes(self) -> list[dict]:
        """Linhas de `questao` com id — base para casar auditoria com o banco."""
        ...

    def atualizar_gabarito(self, id_questao: int, letra: str) -> None:
        """Corrige `resposta_correta` de uma questão já gravada.

        O `load` só insere: a chave de idempotência cobre enunciado e
        alternativas, não o gabarito, então uma resposta corrigida seria
        invisível para ele. Este é o único caminho de escrita sobre linha
        existente.
        """
        ...

    def obter_modulo(self, numero: int, nome: str) -> tuple[int, bool]: ...
    def obter_banco(self, id_modulo: int, nome: str) -> int: ...
    def inserir_questoes(self, bloco: list[Questao]) -> list[int]: ...
    def vincular(self, id_banco: int, ids_questao: list[int]) -> None: ...
    def finalizar(self, *, confirmar: bool) -> None: ...


# ---------------------------------------------------------------- Postgres


def parametros_conexao(url: str) -> dict[str, object]:
    """Quebra a DATABASE_URL em parâmetros soltos, sem depender do parse de URI.

    A senha do projeto contém `@` e `'` sem percent-encoding. Passada como URI,
    o libpq corta no primeiro `@` e tenta resolver um host inexistente
    (`getaddrinfo failed`). Separando as credenciais pelo último `@` e entregando
    cada campo já decodificado, a conexão não depende mais desse escape.
    """
    if "://" not in url:
        raise SystemExit("DATABASE_URL em formato inesperado")

    _esquema, resto = url.split("://", 1)
    credenciais, host_e_banco = resto.rsplit("@", 1)
    usuario, _, senha = credenciais.partition(":")

    servidor, _, caminho = host_e_banco.partition("/")
    banco = caminho.split("?", 1)[0] or "postgres"
    host, _, porta = servidor.partition(":")

    def decodificar(valor: str) -> str:
        # Só desfaz o escape se ele existir — senha com `%` literal seria corrompida.
        return unquote(valor) if re.search(r"%[0-9A-Fa-f]{2}", valor) else valor

    return {
        "host": host,
        "port": int(porta) if porta else 5432,
        "dbname": banco,
        "user": decodificar(usuario),
        "password": decodificar(senha),
        "sslmode": "require",
        "connect_timeout": 30,
    }


class RepositorioPostgres:
    def __init__(self, url: str) -> None:
        self.conn = psycopg.connect(**parametros_conexao(url))

    def alternativas_opcionais(self) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'questao' AND column_name IN ('c','d') "
                "AND is_nullable = 'YES'"
            )
            return len(cur.fetchall()) == 2

    def chaves_existentes(self) -> set[tuple]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT enunciado, a, b, c, d FROM questao")
            return {chave(linha[0], list(linha[1:])) for linha in cur.fetchall()}

    def questoes_existentes(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id_questao, enunciado, a, b, c, d, resposta_correta FROM questao"
            )
            colunas = ("id_questao", "enunciado", "a", "b", "c", "d", "resposta_correta")
            return [dict(zip(colunas, linha)) for linha in cur.fetchall()]

    def atualizar_gabarito(self, id_questao: int, letra: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE questao SET resposta_correta = %s WHERE id_questao = %s",
                (letra, id_questao),
            )

    def obter_modulo(self, numero: int, nome: str) -> tuple[int, bool]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT id_modulo FROM modulo WHERE numero_modulo = %s", (numero,))
            achado = cur.fetchone()
            if achado:
                return achado[0], False
            cur.execute(
                "INSERT INTO modulo (numero_modulo, nome_modulo) VALUES (%s, %s) RETURNING id_modulo",
                (numero, nome),
            )
            return cur.fetchone()[0], True

    def obter_banco(self, id_modulo: int, nome: str) -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id_banco FROM banco_de_questoes WHERE id_modulo = %s AND nome_banco = %s",
                (id_modulo, nome),
            )
            achado = cur.fetchone()
            if achado:
                return achado[0]
            cur.execute(
                "INSERT INTO banco_de_questoes (id_modulo, nome_banco) VALUES (%s, %s) "
                "RETURNING id_banco",
                (id_modulo, nome),
            )
            return cur.fetchone()[0]

    def inserir_questoes(self, bloco: list[Questao]) -> list[int]:
        linhas = [linha_de(q) for q in bloco]
        marcadores = ", ".join(["(" + ", ".join(["%s"] * len(COLUNAS)) + ")"] * len(linhas))
        sql = (
            f"INSERT INTO questao ({', '.join(COLUNAS)}) VALUES {marcadores} RETURNING id_questao"
        )
        parametros = [linha[coluna] for linha in linhas for coluna in COLUNAS]

        with self.conn.cursor() as cur:
            cur.execute(sql, parametros)
            return [linha[0] for linha in cur.fetchall()]

    def vincular(self, id_banco: int, ids_questao: list[int]) -> None:
        if not ids_questao:
            return
        marcadores = ", ".join(["(%s, %s)"] * len(ids_questao))
        parametros: list[int] = []
        for id_questao in ids_questao:
            parametros.extend((id_banco, id_questao))
        with self.conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO banco_has_questao (id_banco, id_questao) VALUES {marcadores} "
                "ON CONFLICT DO NOTHING",
                parametros,
            )

    def finalizar(self, *, confirmar: bool) -> None:
        if confirmar:
            self.conn.commit()
        else:
            self.conn.rollback()
        self.conn.close()


# -------------------------------------------------------------------- REST


class RepositorioRest:
    """Escreve pela API PostgREST do Supabase usando a chave de serviço.

    Sem transação entre requisições: em `simular=True` nada é enviado, e numa
    falha real a carga fica parcial — basta rodar de novo, a deduplicação do
    `load` impede duplicata.
    """

    PAGINA = 1000

    def __init__(self, base_url: str, chave_servico: str, *, simular: bool) -> None:
        self.base = base_url.rstrip("/") + "/rest/v1"
        self.chave = chave_servico
        self.simular = simular
        self._proximo_id_falso = -1

    def _requisitar(self, metodo: str, caminho: str, corpo=None, prefer: str | None = None):
        cabecalhos = {
            "apikey": self.chave,
            "Authorization": f"Bearer {self.chave}",
            "Content-Type": "application/json",
        }
        if prefer:
            cabecalhos["Prefer"] = prefer

        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        req = urllib.request.Request(
            f"{self.base}{caminho}", data=dados, headers=cabecalhos, method=metodo
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resposta:
                bruto = resposta.read().decode("utf-8")
                return json.loads(bruto) if bruto else []
        except urllib.error.HTTPError as erro:
            detalhe = erro.read().decode("utf-8", errors="replace")[:500]
            raise SystemExit(f"PostgREST {metodo} {caminho} → {erro.code}: {detalhe}") from erro

    def _falso_id(self) -> int:
        self._proximo_id_falso -= 1
        return self._proximo_id_falso

    def alternativas_opcionais(self) -> bool:
        # O PostgREST publica as colunas NOT NULL como `required` no seu OpenAPI.
        spec = self._requisitar("GET", "/")
        obrigatorias = spec.get("definitions", {}).get("questao", {}).get("required", [])
        return "c" not in obrigatorias and "d" not in obrigatorias

    def chaves_existentes(self) -> set[tuple]:
        encontradas: set[tuple] = set()
        deslocamento = 0
        while True:
            pagina = self._requisitar(
                "GET",
                f"/questao?select=enunciado,a,b,c,d&limit={self.PAGINA}&offset={deslocamento}",
            )
            for linha in pagina:
                encontradas.add(
                    chave(linha["enunciado"], [linha[coluna] for coluna in "abcd"])
                )
            if len(pagina) < self.PAGINA:
                return encontradas
            deslocamento += self.PAGINA

    def questoes_existentes(self) -> list[dict]:
        encontradas: list[dict] = []
        deslocamento = 0
        while True:
            pagina = self._requisitar(
                "GET",
                "/questao?select=id_questao,enunciado,a,b,c,d,resposta_correta"
                f"&limit={self.PAGINA}&offset={deslocamento}",
            )
            encontradas.extend(pagina)
            if len(pagina) < self.PAGINA:
                return encontradas
            deslocamento += self.PAGINA

    def atualizar_gabarito(self, id_questao: int, letra: str) -> None:
        if self.simular:
            return
        self._requisitar(
            "PATCH",
            f"/questao?id_questao=eq.{id_questao}",
            {"resposta_correta": letra},
            prefer="return=minimal",
        )

    def obter_modulo(self, numero: int, nome: str) -> tuple[int, bool]:
        achado = self._requisitar("GET", f"/modulo?numero_modulo=eq.{numero}&select=id_modulo")
        if achado:
            return achado[0]["id_modulo"], False
        if self.simular:
            return self._falso_id(), True
        criado = self._requisitar(
            "POST",
            "/modulo",
            [{"numero_modulo": numero, "nome_modulo": nome}],
            prefer="return=representation",
        )
        return criado[0]["id_modulo"], True

    def obter_banco(self, id_modulo: int, nome: str) -> int:
        filtro = urllib.parse.quote(nome, safe="")
        achado = self._requisitar(
            "GET", f"/banco_de_questoes?id_modulo=eq.{id_modulo}&nome_banco=eq.{filtro}&select=id_banco"
        )
        if achado:
            return achado[0]["id_banco"]
        if self.simular:
            return self._falso_id()
        criado = self._requisitar(
            "POST",
            "/banco_de_questoes",
            [{"id_modulo": id_modulo, "nome_banco": nome}],
            prefer="return=representation",
        )
        return criado[0]["id_banco"]

    def inserir_questoes(self, bloco: list[Questao]) -> list[int]:
        if self.simular:
            return [self._falso_id() for _ in bloco]
        criadas = self._requisitar(
            "POST", "/questao", [linha_de(q) for q in bloco], prefer="return=representation"
        )
        return [linha["id_questao"] for linha in criadas]

    def vincular(self, id_banco: int, ids_questao: list[int]) -> None:
        if self.simular or not ids_questao:
            return
        self._requisitar(
            "POST",
            "/banco_has_questao",
            [{"id_banco": id_banco, "id_questao": i} for i in ids_questao],
            prefer="resolution=ignore-duplicates,return=minimal",
        )

    def finalizar(self, *, confirmar: bool) -> None:
        return
