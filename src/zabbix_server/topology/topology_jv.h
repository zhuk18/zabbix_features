/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#ifndef ZABBIX_TOPOLOGY_JV_H
#define ZABBIX_TOPOLOGY_JV_H

#include "zbxcommon.h"

/*
 * A small JSON value tree (server/011). The PHP run keeps its state in nested arrays (the run summary, the
 * link candidates, the attrs of a node, the remote attrs of an observation). This tree lets the C port keep
 * the same shapes: an object keeps the order of insertion, a member is found by name, a value is owned by
 * its parent. Every function that takes a `jv_t *` value argument takes ownership of it.
 */
typedef enum
{
	ZBX_JV_NULL = 0,
	ZBX_JV_BOOL,
	ZBX_JV_INT,
	ZBX_JV_DBL,
	ZBX_JV_STR,
	ZBX_JV_ARR,
	ZBX_JV_OBJ
}
zbx_jv_type_t;

typedef struct zbx_jv zbx_jv_t;

zbx_jv_t	*zbx_jv_null(void);
zbx_jv_t	*zbx_jv_bool(int value);
zbx_jv_t	*zbx_jv_int(zbx_int64_t value);
zbx_jv_t	*zbx_jv_dbl(double value);
zbx_jv_t	*zbx_jv_str(const char *value);
zbx_jv_t	*zbx_jv_arr(void);
zbx_jv_t	*zbx_jv_obj(void);
void		zbx_jv_free(zbx_jv_t *value);
zbx_jv_t	*zbx_jv_clone(const zbx_jv_t *value);

/* Parse a JSON text; NULL if it is not valid JSON. An empty or NULL text is invalid. */
zbx_jv_t	*zbx_jv_parse(const char *json);
/* the text of a JSON column as an object: an empty object for NULL, empty, invalid or not an object (PHP `json_decode($text, true) ?: []` of an attrs column) */
zbx_jv_t	*zbx_jv_parse_obj(const char *text);
/* Serialize (compact). The result is allocated, free with zbx_free(). */
char		*zbx_jv_dump(const zbx_jv_t *value);

zbx_jv_type_t	zbx_jv_type(const zbx_jv_t *value);
int		zbx_jv_is_null(const zbx_jv_t *value);		/* NULL pointer or JSON null */
/* element count of an array or object, 0 for a scalar */
int		zbx_jv_len(const zbx_jv_t *value);
/* the value as the PHP loose reading would give it; a missing or other-typed value gives the default */
zbx_int64_t	zbx_jv_as_int(const zbx_jv_t *value, zbx_int64_t def);
const char	*zbx_jv_as_str(const zbx_jv_t *value, const char *def);	/* only for ZBX_JV_STR */
int		zbx_jv_as_bool(const zbx_jv_t *value, int def);
char		*zbx_jv_text(const zbx_jv_t *value);

/* objects */
zbx_jv_t	*zbx_jv_get(const zbx_jv_t *object, const char *key);		/* NULL if absent (or not an object) */
zbx_jv_t	*zbx_jv_set(zbx_jv_t *object, const char *key, zbx_jv_t *value);	/* replaces; returns value */
zbx_jv_t	*zbx_jv_obj_at(zbx_jv_t *object, const char *key);		/* the member as an object, created when absent */
zbx_jv_t	*zbx_jv_arr_at(zbx_jv_t *object, const char *key);		/* the member as an array, created when absent */
void		zbx_jv_del(zbx_jv_t *object, const char *key);
int		zbx_jv_has(const zbx_jv_t *object, const char *key);
const char	*zbx_jv_key_at(const zbx_jv_t *object, int index);
zbx_jv_t	*zbx_jv_val_at(const zbx_jv_t *container, int index);		/* object member or array element */
/* the member as a counter: adds `by` (a missing member counts as 0) and returns the new value */
zbx_int64_t	zbx_jv_inc(zbx_jv_t *object, const char *key, zbx_int64_t by);
/* shortcuts that read a member */
zbx_int64_t	zbx_jv_get_int(const zbx_jv_t *object, const char *key, zbx_int64_t def);
const char	*zbx_jv_get_str(const zbx_jv_t *object, const char *key, const char *def);

/* arrays */
zbx_jv_t	*zbx_jv_push(zbx_jv_t *array, zbx_jv_t *value);			/* appends; returns value */
void		zbx_jv_remove_at(zbx_jv_t *array, int index);			/* frees the element */

/* equal as PHP `==` of decoded arrays is NOT meant: equality is structural, objects ignore member order */
int		zbx_jv_equal(const zbx_jv_t *a, const zbx_jv_t *b);

#endif
