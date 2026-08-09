# Pipeline de Questões

Extrai as questões das provas em PDF e carrega na tabela `questao` do Bibi-Go.

## Instalação

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows
pip install -r requirements.txt
```

O `.env` desta pasta precisa da `DATABASE_URL` do Supabase. Ele está no `.gitignore`
junto com `data/` — **não versione nenhum dos dois**, a URL carrega a senha do banco.

## Uso

```bash
set PYTHONPATH=src                                        # Windows (cmd)
python -m pipeline_questoes.cli extract                   # PDFs → data/questoes.json + revisao.csv
python -m pipeline_questoes.cli images                    # PDFs → data/imagens/ + relatorio_imagens.csv
python -m pipeline_questoes.cli load --dry-run            # simula, sem gravar
python -m pipeline_questoes.cli load                      # grava de verdade
python -m pipeline_questoes.cli all                       # os três em sequência
```

**Antes do primeiro `load`**, aplique `migrations/001_relax_alternativas.sql` no SQL Editor
do Supabase. Sem isso o `load` aborta antes de gravar qualquer coisa, avisando quantas
questões não caberiam no schema.

### Transportes

| | `--via postgres` (padrão) | `--via rest` |
|---|---|---|
| Credencial | `DATABASE_URL` | `SUPABASE_SECRET_KEY` |
| Transação | uma por prova | nenhuma entre requisições |
| Falha no meio | reverte tudo | deixa carga parcial; rode de novo |

```bash
python -m pipeline_questoes.cli load --via rest --dry-run
python -m pipeline_questoes.cli load --via rest
```

O `--via rest` existe porque a senha em `DATABASE_URL` está desatualizada
(`password authentication failed`), enquanto a chave de serviço segue válida.
Ao corrigir a senha, **percent-encode os caracteres especiais** (`@` → `%40`,
`'` → `%27`): sem isso o libpq corta a URI no primeiro `@` e falha com
`getaddrinfo failed`. O `parametros_conexao()` já contorna isso, mas
`Bibi-Go/src/lib/db.ts` passa a URL crua para o `pg` e continua vulnerável.

## Resultado atual

| | Detran | Prova Geral | Total |
|---|---|---|---|
| Aprovadas | 337 | 30 | **367** |
| ↳ 4 alternativas | 205 | 30 | 235 |
| ↳ 3 alternativas | 37 | 0 | 37 |
| ↳ 2 alternativas | 95 | 0 | 95 |
| ↳ dependem de imagem | 20 | 1 | 21 |
| Para revisão manual | 5 | 0 | 5 |

As 5 de revisão saem em `data/revisao.csv`: 4 duplicatas exatas (180, 181, 184,
185) e a 341, que é um marcador sem enunciado. Os 3 gabaritos que o PDF imprimiu
com marcação defeituosa foram resolvidos em `gabaritos_manuais.json` (seção
abaixo) e já entram como aprovadas.

## Como cada PDF é lido

**`147943605-Prova-Detran-Com-Gabarito.pdf`** — apesar do nome, o arquivo **não imprime
nenhuma lista de gabarito**. A alternativa correta é desenhada com um subset de fonte
diferente (`/TPFAOO+Calibri`) do resto do texto (`/OEACLU+Calibri`). É esse contraste que
reconstrói o gabarito. Nenhuma alternativa do documento tem negrito parcial, então o sinal
é confiável — o negrito de ênfase só aparece em enunciado, que não é usado para gabarito.

Defeitos do PDF de origem tratados em `normalize.py`:

- **Alternativas em branco** (36) — o documento imprime `b)`/`d)` sem texto ao lado.
  São descartadas e as letras restantes recompactadas para `a, b, c…`, sem buraco no meio.
- **Respostas que quebram linha** (9) — a continuação ganha um marcador falso
  (ex.: na questão 240 o `(d)` é o final da frase do `(c)`). Reconhecida por começar em
  minúscula e ter o mesmo estado de negrito da anterior.
- **Marcadores inconsistentes** — `a)`, `(a)` e `A)` no mesmo documento, e 2 casos colados
  ao texto no mesmo trecho (`'321)  Nossa vida em sociedade...'`). Por isso o parser casa
  prefixo em laço, e não a linha inteira.
- **Numeração que pula e repete** (300 → 321) — as questões são acumuladas em lista, por
  ordem de ocorrência. Um dict por número perderia questões.

**`630151751-28-PROVA-GERAL-pdf.pdf`** — tem gabarito em texto no rodapé
(`1B, 2A, 3B, ...`), conferido contra as 30 questões. Complicações:

- **Duas colunas** (divisor em x≈300). Lido na ordem natural, o texto intercala a questão 1
  com a 10. Os trechos são reagrupados por coluna antes de parsear.
- **O rodapé de gabarito atravessa as duas colunas**, então precisa ser lido em largura
  total (senão vem truncado em `16B`) e filtrado do fluxo de questões (senão entra como
  continuação da última alternativa de cada coluna).
- **Dois trechos fantasma** (`' ouve'`, `' , houve'`, restos de revisão) ancorados em x=0,y=0,
  que caíam no fim da coluna esquerda.

## Decisões de modelagem

- **`c` e `d` viraram nullable** (`migrations/001`) para caber as 130 questões de 2–3
  alternativas. `a` e `b` seguem `NOT NULL` porque a compactação garante que as letras
  presentes são sempre um prefixo de `a,b,c,d`.
- **Imagens não vão para o banco** — `questao` não tem coluna para isso. As 23 imagens são
  salvas em `data/imagens/` e `relatorio_imagens.csv` mapeia as 21 questões cujo enunciado
  cita uma figura ("A mensagem contida na placa à direita é:"). Elas **entram no banco assim
  mesmo**, mas ficam difíceis de responder sem a imagem — a lista serve para revisão.
- **Escrita direta nas tabelas**, não via `fn_admin_find_or_create_question`: o corpo dessa
  função não existe no repositório, só na instância Supabase.
- **Um módulo por prova**, com bancos de 11 questões — o tamanho que `create-batch.ts` e
  `generate.ts` assumem.
- **Idempotência é feita no Python**: `questao` não tem UNIQUE em `enunciado`, então o
  `load` lê as chaves existentes antes de inserir. Rodar duas vezes não duplica.

## Auditoria dos gabaritos

Os 367 gabaritos foram auditados um a um contra o CTB e a doutrina de direção
defensiva. `data/auditoria.csv` guarda o veredito de cada questão, com
justificativa e — nas corrigidas — a fonte e o gabarito original.

| Veredito | Quantas |
|---|---|
| `ok` | 357 |
| `errada` (corrigida) | 3 |
| `suspeita` (relatada, não alterada) | 7 |

Três camadas de verificação, da mais objetiva para a mais frágil:

1. **Cruzamento mecânico** — questões diferentes sobre o mesmo fato legal (pontos
   por infração, prazos, velocidades) precisam concordar. Nenhuma contradição de
   pontuação apareceu; a que apareceu foi a Q274 × Q279, que perguntam a mesma
   coisa e respondiam diferente.
2. **Julgamento contra o CTB**, em 15 lotes de 25.
3. **Imagens** — as 18 questões que mostram placa foram conferidas abrindo o JPG
   extraído. Eram as únicas nunca verificadas.

**A corroboração externa derrubou 5 das 8 suspeitas que levantei** — art. 229,
art. 230 (duas), placa TAR-03 e Resolução CONTRAN 940/2022 confirmaram o gabarito
do PDF e refutaram minha leitura. Por isso o `audit-aplicar` **exige a coluna
`fonte` preenchida** para gravar: sem fonte, a linha não entra, mesmo marcada
como errada.

### Comandos

```bash
python -m pipeline_questoes.cli audit-preparar --via rest   # lotes + planilha + cruzamento
python -m pipeline_questoes.cli audit-aplicar --dry-run      # o que seria gravado
python -m pipeline_questoes.cli audit-aplicar --via rest     # grava
```

O `audit-aplicar` é o **único** caminho de escrita sobre linha existente: a chave
de idempotência do `load` cobre enunciado e alternativas, não o gabarito, então
uma resposta corrigida seria invisível para ele.

### Gabaritos resolvidos à mão

`gabaritos_manuais.json` é o que torna as correções **reproduzíveis a partir do
PDF** — sem ele, um `extract` + `load` em banco limpo traria os gabaritos errados
de volta. Duas origens, distinguidas pelo campo `motivo`:

| Questão | Resposta | Motivo | Base |
|---|---|---|---|
| 6 | b | correção | art. 163 c/c 162 III — medida administrativa é retenção do veículo, não recolhimento da CNH |
| 140 | b | ilegível | art. 49 — nenhuma alternativa veio em negrito |
| 184 | a | ilegível | art. 169 — as quatro vieram em negrito; confirmado pela Q172 |
| 250 | b | ilegível | art. 265 — (a) e (b) vieram ambas em negrito |
| 279 | a | correção | distância de frenagem ≠ distância de parada; a Q274 responde certo |
| 283 | b | correção | mesma base da Q6 |

A 184 não entra no banco: com o gabarito resolvido ela vira duplicata exata da
172. A 341 segue fora — é um marcador `341)` sem enunciado.

**Não adicione entrada sem `fonte`.** A função que grava esse arquivo também se
recusa a perder entradas existentes — ele é a única memória das correções.

### As 7 suspeitas em aberto

Nenhuma foi alterada; todas estão em `data/auditoria.csv` com a justificativa.

- **Q154, Q155** — defeito da *minha* extração, não do gabarito: a regra de fusão
  de continuação juntou alternativas que deveriam ficar separadas. O gabarito
  está certo; a questão está deformada.
- **Q214** — a alternativa (c) é literalmente `X`, lixo vindo do PDF.
- **Q22, Q321** ("apreensão da CNH", "apreensão do veículo") — redação anterior à
  Lei 13.281/2016, que trocou apreensão por retenção. Sob a lei atual não têm
  resposta certa.
- **Q237** — ambiguidade real entre ação evasiva e luzes de posição.
- **Q323** — manda pôr um pano entre os dentes em caso de convulsão. Era a
  orientação da época, hoje contraindicada. Vale reescrever antes de usar.
