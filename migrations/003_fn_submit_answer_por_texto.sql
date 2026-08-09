-- ==============================================
-- 003 — fn_submit_answer passa a comparar TEXTO, não letra
-- ==============================================
--
-- BUG que isto corrige (introduzido na migração 002):
--
-- A versão anterior declarava `p_user_response character` (ou seja, char(1)) e
-- comparava a letra enviada pelo cliente com `questao.resposta_correta`. Dois
-- problemas, ambos visíveis em produção:
--
--   1. O front envia o TEXTO da alternativa escolhida, não a letra —
--      lesson.tsx:524 monta `userResponseText = userSelectedOption?.texto`.
--      Um texto em char(1) estoura com SQLSTATE 22001
--      ("value too long for type character(1)") e o POST /api/progress dá 500.
--
--   2. Mesmo que coubesse, comparar letra seria errado por construção:
--      /api/questions embaralha os textos das alternativas e reatribui a/b/c/d
--      por POSIÇÃO (questions/index.ts:56-63). A letra que o aluno vê não é a
--      letra do banco. Por isso o handler devolve `respostaCorretaTexto`, e não
--      a letra — comparar texto é o único caminho correto.
--
-- O sintoma para o aluno era acertar a questão e receber "Errou".
--
-- `user_progress.user_response` continua char(1): guardamos a LETRA deduzida do
-- texto, preservando o CHECK (user_response IN ('a','b','c','d')). Quando o
-- texto não casa com nenhuma alternativa, grava NULL — o CHECK aceita NULL.
--
-- O DROP é necessário: mudar o tipo de um parâmetro não substitui a função,
-- cria uma sobrecarga, e o PostgREST passaria a ver duas candidatas ambíguas.

DROP FUNCTION IF EXISTS fn_submit_answer(uuid, integer, character, integer);
DROP FUNCTION IF EXISTS fn_submit_answer(uuid, integer, text, integer);

CREATE FUNCTION fn_submit_answer(
  p_user_id       uuid,
  p_id_questao    integer,
  p_user_response text,
  p_block_limit   integer
)
RETURNS TABLE (
  "notFound"             boolean,
  acertou                boolean,
  "respostaCorretaTexto" text,
  explicacao             text,
  "firstAttempt"         boolean
)
LANGUAGE plpgsql
VOLATILE
AS $$
DECLARE
  v_questao  questao%ROWTYPE;
  v_escolha  text;
  v_letra    char(1);
  v_acertou  boolean;
  v_texto    text;
  v_primeira boolean := false;
BEGIN
  SELECT * INTO v_questao FROM questao q WHERE q.id_questao = p_id_questao;

  IF NOT FOUND THEN
    RETURN QUERY SELECT true, false, NULL::text, NULL::text, false;
    RETURN;
  END IF;

  -- Normaliza dos dois lados: o texto faz uma viagem de ida e volta por JSON,
  -- então espaço a mais não pode custar o acerto do aluno.
  v_escolha := regexp_replace(lower(btrim(coalesce(p_user_response, ''))), '\s+', ' ', 'g');

  v_letra := CASE v_escolha
    WHEN regexp_replace(lower(btrim(coalesce(v_questao.a, ''))), '\s+', ' ', 'g') THEN 'a'
    WHEN regexp_replace(lower(btrim(coalesce(v_questao.b, ''))), '\s+', ' ', 'g') THEN 'b'
    WHEN regexp_replace(lower(btrim(coalesce(v_questao.c, ''))), '\s+', ' ', 'g') THEN 'c'
    WHEN regexp_replace(lower(btrim(coalesce(v_questao.d, ''))), '\s+', ' ', 'g') THEN 'd'
    ELSE NULL
  END;

  -- Texto vazio nunca casa: v_escolha = '' só bateria com uma alternativa vazia,
  -- e a migração 001 garante que alternativa presente nunca é string vazia.
  v_acertou := v_letra IS NOT NULL AND v_letra = lower(v_questao.resposta_correta);

  v_texto := CASE lower(v_questao.resposta_correta)
               WHEN 'a' THEN v_questao.a
               WHEN 'b' THEN v_questao.b
               WHEN 'c' THEN v_questao.c
               WHEN 'd' THEN v_questao.d
             END;

  --só a primeira tentativa conta; a UNIQUE (user_id, id_questao) garante isso
  INSERT INTO user_progress (user_id, id_questao, acertou, user_response)
  VALUES (p_user_id, p_id_questao, v_acertou, v_letra)
  ON CONFLICT (user_id, id_questao) DO NOTHING;

  v_primeira := FOUND;

  --reavalia a conclusão de cada bloco que contém esta questão
  IF v_primeira THEN
    INSERT INTO user_module_progress (user_id, id_modulo, id_banco, is_completed, updated_at)
    SELECT
      p_user_id,
      bq.id_modulo,
      bq.id_banco,
      (
        SELECT count(*)
        FROM banco_has_questao bh2
        JOIN user_progress up ON up.id_questao = bh2.id_questao
                             AND up.user_id = p_user_id
        WHERE bh2.id_banco = bq.id_banco
      ) >= LEAST(
        p_block_limit,
        (SELECT count(*) FROM banco_has_questao bh3 WHERE bh3.id_banco = bq.id_banco)
      ),
      now()
    FROM banco_has_questao bh
    JOIN banco_de_questoes bq ON bq.id_banco = bh.id_banco
    WHERE bh.id_questao = p_id_questao
    ON CONFLICT (user_id, id_modulo, id_banco) DO UPDATE
      SET is_completed = user_module_progress.is_completed OR EXCLUDED.is_completed,
          updated_at   = now();
  END IF;

  RETURN QUERY SELECT false, v_acertou, v_texto, v_questao.explicacao, v_primeira;
END;
$$;

GRANT EXECUTE ON FUNCTION fn_submit_answer(uuid, integer, text, integer)
  TO service_role, authenticated;

NOTIFY pgrst, 'reload schema';
