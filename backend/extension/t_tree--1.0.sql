CREATE OR REPLACE FUNCTION ttree_handler(internal)
RETURNS index_am_handler
AS 'MODULE_PATHNAME'
LANGUAGE C STRICT;

CREATE ACCESS METHOD ttree TYPE INDEX HANDLER ttree_handler;

CREATE OPERATOR FAMILY ttree_int4_ops USING ttree;

CREATE OPERATOR CLASS ttree_int4_ops
DEFAULT FOR TYPE int4 USING ttree FAMILY ttree_int4_ops AS
    OPERATOR 1 <,
    OPERATOR 2 <=,
    OPERATOR 3 =,
    OPERATOR 4 >=,
    OPERATOR 5 >,
    FUNCTION 1 btint4cmp(int4, int4);
