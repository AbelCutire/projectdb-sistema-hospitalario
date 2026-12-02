#include "t_tree.h"

PG_MODULE_MAGIC;

static TNode        *raiz_global = NULL;
static MemoryContext TTreeContext = NULL;

/* Crear nodo en TTreeContext */
static TNode *node_new(void)
{
    TNode *n;

    if (!TTreeContext)
        TTreeContext = AllocSetContextCreate(TopMemoryContext, "TTreeContext", ALLOCSET_DEFAULT_SIZES);
    n = (TNode *) MemoryContextAllocZero(TTreeContext, sizeof(TNode));
    if (!n)
        ereport(ERROR, (errcode(ERRCODE_OUT_OF_MEMORY), errmsg("Sin memoria en TTreeContext")));
    n->height = 1;
    return n;
}

/* Altura del nodo */
static inline int node_height(TNode *n) { return n ? n->height : 0; }

/* Clave minima del nodo */
static inline int32 node_min(TNode *n) { return n->entries[0].key; }

/* Clave maxima del nodo */
static inline int32 node_max(TNode *n) { return n->entries[n->nkeys - 1].key; }

/* Actualizar altura AVL */
static void update_height(TNode *n)
{
    int lh, rh;

    if (!n) return;
    lh = node_height(n->left);
    rh = node_height(n->right);
    n->height = 1 + (lh > rh ? lh : rh);
}

/* Factor de balance AVL */
static inline int balance_factor(TNode *n)
{
    return n ? node_height(n->left) - node_height(n->right) : 0;
}

/* Busqueda binaria lower_bound */
static int node_lower_bound(TNode *n, int32 key)
{
    int lo = 0, hi = n->nkeys, mid;

    while (lo < hi) {
        mid = lo + (hi - lo) / 2;
        if (n->entries[mid].key < key) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

/* Insertar entrada ordenada */
static void node_insert_entry(TNode *n, TEntry e)
{
    int i = n->nkeys - 1;

    while (i >= 0 && n->entries[i].key > e.key) {
        n->entries[i + 1] = n->entries[i];
        i--;
    }
    n->entries[i + 1] = e;
    n->nkeys++;
}

/* Rotacion AVL derecha */
static TNode *rotate_right(TNode *y)
{
    TNode *x = y->left;

    y->left = x->right;
    x->right = y;
    update_height(y);
    update_height(x);
    return x;
}

/* Rotacion AVL izquierda */
static TNode *rotate_left(TNode *x)
{
    TNode *y = x->right;

    x->right = y->left;
    y->left = x;
    update_height(x);
    update_height(y);
    return y;
}

/* Balanceo AVL */
static TNode *rebalance(TNode *n)
{
    int bf;

    if (!n) return NULL;
    update_height(n);
    bf = balance_factor(n);

    if (bf > 1) {
        if (balance_factor(n->left) < 0)
            n->left = rotate_left(n->left);
        return rotate_right(n);
    }
    if (bf < -1) {
        if (balance_factor(n->right) > 0)
            n->right = rotate_right(n->right);
        return rotate_left(n);
    }
    return n;
}

/* Insercion recursiva en T-Tree */
static TNode *insert_node(TNode *node, TEntry e)
{
    TEntry displaced;
    int32 kmin, kmax;

    if (!node) {
        TNode *n = node_new();
        n->entries[0] = e;
        n->nkeys = 1;
        return n;
    }

    kmin = node_min(node);
    kmax = node_max(node);

    if (e.key >= kmin && e.key <= kmax) {
        if (node->nkeys < MAX_KEYS) {
            node_insert_entry(node, e);
        } else {
            displaced = node->entries[--node->nkeys];
            node_insert_entry(node, e);
            node->right = insert_node(node->right, displaced);
        }
        return rebalance(node);
    }

    if (e.key < kmin)
        node->left = insert_node(node->left, e);
    else
        node->right = insert_node(node->right, e);

    return rebalance(node);
}

/* Apilar rama izquierda en rango */
static void push_left(TTreeScanState *st, TNode *cur)
{
    while (cur && st->top < STACK_MAX) {
        if (st->has_lo && node_max(cur) < st->lo) {
            cur = cur->right;
        } else if (st->has_hi && node_min(cur) > st->hi) {
            cur = cur->left;
        } else {
            st->stack[st->top++] = cur;
            cur = cur->left;
        }
    }
}

/* Estimacion de costo para planner */
static void ttree_costestimate(PlannerInfo *root, IndexPath *path, double loop_count,
                               Cost *indexStartupCost, Cost *indexTotalCost,
                               Selectivity *indexSelectivity, double *indexCorrelation,
                               double *indexPages)
{
    *indexStartupCost = 0.0;
    *indexTotalCost = 1.0;
    *indexSelectivity = 0.001;
    *indexCorrelation = 0.0;
    *indexPages = 1.0;
}

/* Stub tabla vacia */
static void ttree_buildempty(Relation index) {}

/* Stub bulkdelete */
static IndexBulkDeleteResult *ttree_bulkdelete(IndexVacuumInfo *info, IndexBulkDeleteResult *stats,
                                               IndexBulkDeleteCallback callback, void *callback_state)
{
    return stats;
}

/* Stub vacuumcleanup */
static IndexBulkDeleteResult *ttree_vacuumcleanup(IndexVacuumInfo *info, IndexBulkDeleteResult *stats)
{
    return stats;
}

/* Callback de construccion por tupla */
static void ttree_build_callback(Relation index, ItemPointer tid, Datum *values,
                                 bool *isnull, bool tupleIsAlive, void *state)
{
    TEntry e;

    if (isnull[0]) return;
    e.key = DatumGetInt32(values[0]);
    e.tid = *tid;
    raiz_global = insert_node(raiz_global, e);
}

/* Construir indice completo */
IndexBuildResult *ttree_build(Relation heap, Relation index, IndexInfo *indexInfo)
{
    IndexBuildResult *result = (IndexBuildResult *) palloc0(sizeof(IndexBuildResult));
    double reltuples;

    if (TTreeContext) {
        MemoryContextDelete(TTreeContext);
        TTreeContext = NULL;
    }
    raiz_global = NULL;

    reltuples = table_index_build_scan(heap, index, indexInfo, true, true,
                                       ttree_build_callback, NULL, NULL);
    result->heap_tuples = reltuples;
    result->index_tuples = reltuples;
    return result;
}

/* Insertar tupla en DML */
bool ttree_insert_tuple(Relation rel, Datum *values, bool *isnull, ItemPointer ht_ctid,
                        Relation heapRel, IndexUniqueCheck checkUnique,
                        bool indexUnchanged, IndexInfo *indexInfo)
{
    TEntry e;

    if (isnull[0]) return false;
    e.key = DatumGetInt32(values[0]);
    e.tid = *ht_ctid;
    raiz_global = insert_node(raiz_global, e);
    return true;
}

/* Iniciar scan */
IndexScanDesc ttree_beginscan(Relation rel, int nkeys, int norderbys)
{
    IndexScanDesc scan = RelationGetIndexScan(rel, nkeys, norderbys);

    scan->opaque = palloc0(sizeof(TTreeScanState));
    return scan;
}

/* Configurar limites y pila del scan */
void ttree_rescan(IndexScanDesc scan, ScanKey keys, int nkeys,
                  ScanKey orderbys, int norderbys)
{
    TTreeScanState *st = (TTreeScanState *) scan->opaque;
    int i;
    int32 v;

    if (keys && scan->numberOfKeys > 0)
        memmove(scan->keyData, keys, scan->numberOfKeys * sizeof(ScanKeyData));

    memset(st, 0, sizeof(TTreeScanState));

    for (i = 0; i < scan->numberOfKeys; i++) {
        if (scan->keyData[i].sk_flags & SK_ISNULL) return;
        v = DatumGetInt32(scan->keyData[i].sk_argument);

        switch (scan->keyData[i].sk_strategy) {
            case STRAT_GT:
                if (v == PG_INT32_MAX) return;
                v++;
                if (!st->has_lo || v > st->lo) { st->lo = v; st->has_lo = true; }
                break;
            case STRAT_GE:
                if (!st->has_lo || v > st->lo) { st->lo = v; st->has_lo = true; }
                break;
            case STRAT_EQ:
                if (!st->has_lo || v > st->lo) { st->lo = v; st->has_lo = true; }
                if (!st->has_hi || v < st->hi) { st->hi = v; st->has_hi = true; }
                break;
            case STRAT_LT:
                if (v == PG_INT32_MIN) return;
                v--;
                if (!st->has_hi || v < st->hi) { st->hi = v; st->has_hi = true; }
                break;
            case STRAT_LE:
                if (!st->has_hi || v < st->hi) { st->hi = v; st->has_hi = true; }
                break;
        }
    }

    if (st->has_lo && st->has_hi && st->lo > st->hi) return;
    push_left(st, raiz_global);
}

/* Obtener siguiente tupla en orden */
bool ttree_gettuple(IndexScanDesc scan, ScanDirection dir)
{
    TTreeScanState *st = (TTreeScanState *) scan->opaque;
    TNode *cur;
    int32 k;

    while (st->top > 0) {
        cur = st->stack[st->top - 1];
        if (st->eidx == 0 && st->has_lo && node_min(cur) < st->lo)
            st->eidx = node_lower_bound(cur, st->lo);

        if (st->eidx < cur->nkeys) {
            k = cur->entries[st->eidx].key;
            if (st->has_hi && k > st->hi) {
                st->top = 0;
                return false;
            }
            scan->xs_heaptid = cur->entries[st->eidx].tid;
            scan->xs_recheck = false;
            st->eidx++;
            return true;
        }

        st->top--;
        st->eidx = 0;
        push_left(st, cur->right);
    }
    return false;
}

/* Finalizar scan */
void ttree_endscan(IndexScanDesc scan)
{
    if (scan->opaque) pfree(scan->opaque);
}

PG_FUNCTION_INFO_V1(ttree_handler);

/* Handler principal del Access Method */
Datum ttree_handler(PG_FUNCTION_ARGS)
{
    IndexAmRoutine *am = makeNode(IndexAmRoutine);

    am->amstrategies   = 5;
    am->amsupport      = 1;
    am->amcanorder     = false;
    am->amcanunique    = false;
    am->amcanmulticol  = false;
    am->amoptionalkey  = true;
    am->amsearcharray  = false;
    am->amsearchnulls  = false;
    am->amstorage      = false;
    am->amclusterable  = false;
    am->ampredlocks    = false;

    am->ambuild         = ttree_build;
    am->ambuildempty    = ttree_buildempty;
    am->aminsert        = ttree_insert_tuple;
    am->ambulkdelete    = ttree_bulkdelete;
    am->amvacuumcleanup = ttree_vacuumcleanup;
    am->amcostestimate  = ttree_costestimate;
    am->ambeginscan     = ttree_beginscan;
    am->amrescan        = ttree_rescan;
    am->amgettuple      = ttree_gettuple;
    am->amendscan       = ttree_endscan;

    PG_RETURN_POINTER(am);
}
