#ifndef T_TREE_H
#define T_TREE_H

#include "postgres.h"
#include "fmgr.h"
#include "access/amapi.h"
#include "access/relscan.h"
#include "access/skey.h"
#include "access/tableam.h"
#include "catalog/index.h"
#include "commands/vacuum.h"
#include "nodes/execnodes.h"
#include "nodes/pathnodes.h"
#include "optimizer/cost.h"
#include "utils/memutils.h"

#define MAX_KEYS   4
#define MIN_KEYS   2
#define STACK_MAX  64

#define STRAT_LT   1
#define STRAT_LE   2
#define STRAT_EQ   3
#define STRAT_GE   4
#define STRAT_GT   5

typedef struct {
    int32           key;
    ItemPointerData tid;
} TEntry;

typedef struct TNode {
    TEntry        entries[MAX_KEYS];
    int           nkeys;
    int           height;
    struct TNode *left;
    struct TNode *right;
} TNode;

typedef struct {
    TNode *stack[STACK_MAX];
    int    top;
    int    eidx;
    int32  lo;
    int32  hi;
    bool   has_lo;
    bool   has_hi;
} TTreeScanState;

IndexBuildResult *ttree_build(Relation heap, Relation index, IndexInfo *indexInfo);
bool ttree_insert_tuple(Relation rel, Datum *values, bool *isnull, ItemPointer ht_ctid,
                        Relation heapRel, IndexUniqueCheck checkUnique,
                        bool indexUnchanged, IndexInfo *indexInfo);
IndexScanDesc ttree_beginscan(Relation rel, int nkeys, int norderbys);
void ttree_rescan(IndexScanDesc scan, ScanKey keys, int nkeys,
                  ScanKey orderbys, int norderbys);
bool ttree_gettuple(IndexScanDesc scan, ScanDirection dir);
void ttree_endscan(IndexScanDesc scan);
Datum ttree_handler(PG_FUNCTION_ARGS);

#endif
