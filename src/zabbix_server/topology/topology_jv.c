/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "topology_jv.h"

#include "zbxstr.h"
#include <errno.h>
#include <math.h>

struct zbx_jv
{
	zbx_jv_type_t	type;
	union
	{
		int		b;
		zbx_int64_t	i;
		double		d;
		char		*s;
	}
	u;
	/* ARR and OBJ: n elements; keys[] only for OBJ */
	int		n;
	int		alloc;
	char		**keys;
	zbx_jv_t	**vals;
};

static int	jv_is_int64(const char *s, zbx_int64_t *out)
{
	char	*end;

	if ('\0' == *s)
		return FAIL;
	errno = 0;
	*out = (zbx_int64_t)strtoll(s, &end, 10);
	return '\0' == *end && 0 == errno ? SUCCEED : FAIL;
}

static zbx_jv_t	*jv_new(zbx_jv_type_t type)
{
	zbx_jv_t	*v = (zbx_jv_t *)zbx_calloc(NULL, 1, sizeof(zbx_jv_t));

	v->type = type;
	return v;
}

zbx_jv_t	*zbx_jv_null(void)
{
	return jv_new(ZBX_JV_NULL);
}

zbx_jv_t	*zbx_jv_bool(int value)
{
	zbx_jv_t	*v = jv_new(ZBX_JV_BOOL);

	v->u.b = 0 != value;
	return v;
}

zbx_jv_t	*zbx_jv_int(zbx_int64_t value)
{
	zbx_jv_t	*v = jv_new(ZBX_JV_INT);

	v->u.i = value;
	return v;
}

zbx_jv_t	*zbx_jv_dbl(double value)
{
	zbx_jv_t	*v = jv_new(ZBX_JV_DBL);

	v->u.d = value;
	return v;
}

zbx_jv_t	*zbx_jv_str(const char *value)
{
	zbx_jv_t	*v = jv_new(ZBX_JV_STR);

	v->u.s = zbx_strdup(NULL, NULL != value ? value : "");
	return v;
}

zbx_jv_t	*zbx_jv_arr(void)
{
	return jv_new(ZBX_JV_ARR);
}

zbx_jv_t	*zbx_jv_obj(void)
{
	return jv_new(ZBX_JV_OBJ);
}

void	zbx_jv_free(zbx_jv_t *value)
{
	if (NULL == value)
		return;
	if (ZBX_JV_STR == value->type)
		zbx_free(value->u.s);
	for (int i = 0; i < value->n; i++)
	{
		if (NULL != value->keys)
			zbx_free(value->keys[i]);
		zbx_jv_free(value->vals[i]);
	}
	zbx_free(value->keys);
	zbx_free(value->vals);
	zbx_free(value);
}

static void	jv_grow(zbx_jv_t *c)
{
	if (c->n < c->alloc)
		return;
	c->alloc = 0 == c->alloc ? 4 : c->alloc * 2;
	c->vals = (zbx_jv_t **)zbx_realloc(c->vals, sizeof(zbx_jv_t *) * (size_t)c->alloc);
	if (ZBX_JV_OBJ == c->type)
		c->keys = (char **)zbx_realloc(c->keys, sizeof(char *) * (size_t)c->alloc);
}

zbx_jv_t	*zbx_jv_clone(const zbx_jv_t *value)
{
	zbx_jv_t	*v;

	if (NULL == value)
		return zbx_jv_null();
	v = jv_new(value->type);
	v->u = value->u;
	if (ZBX_JV_STR == value->type)
		v->u.s = zbx_strdup(NULL, value->u.s);
	for (int i = 0; i < value->n; i++)
	{
		jv_grow(v);
		if (ZBX_JV_OBJ == value->type)
			v->keys[v->n] = zbx_strdup(NULL, value->keys[i]);
		v->vals[v->n++] = zbx_jv_clone(value->vals[i]);
	}
	return v;
}

zbx_jv_type_t	zbx_jv_type(const zbx_jv_t *value)
{
	return NULL == value ? ZBX_JV_NULL : value->type;
}

int	zbx_jv_is_null(const zbx_jv_t *value)
{
	return NULL == value || ZBX_JV_NULL == value->type;
}

int	zbx_jv_len(const zbx_jv_t *value)
{
	return NULL != value && (ZBX_JV_ARR == value->type || ZBX_JV_OBJ == value->type) ? value->n : 0;
}

zbx_int64_t	zbx_jv_as_int(const zbx_jv_t *value, zbx_int64_t def)
{
	zbx_int64_t	i;

	if (NULL == value)
		return def;
	switch (value->type)
	{
		case ZBX_JV_INT:
			return value->u.i;
		case ZBX_JV_DBL:
			/* a cast of inf, nan or a number beyond int64 is undefined in C: the default stands */
			if (!(value->u.d > -9.2e18 && value->u.d < 9.2e18))
				return def;
			return (zbx_int64_t)value->u.d;
		case ZBX_JV_BOOL:
			return value->u.b;
		case ZBX_JV_STR:
			if (SUCCEED == jv_is_int64(value->u.s, &i))
				return i;
			return def;
		default:
			return def;
	}
}

const char	*zbx_jv_as_str(const zbx_jv_t *value, const char *def)
{
	return NULL != value && ZBX_JV_STR == value->type ? value->u.s : def;
}

int	zbx_jv_as_bool(const zbx_jv_t *value, int def)
{
	if (NULL == value)
		return def;
	switch (value->type)
	{
		case ZBX_JV_BOOL:
			return value->u.b;
		case ZBX_JV_INT:
			return 0 != value->u.i;
		case ZBX_JV_NULL:
			return 0;
		default:
			return def;
	}
}

static int	jv_find(const zbx_jv_t *o, const char *key)
{
	if (NULL == o || ZBX_JV_OBJ != o->type)
		return -1;
	for (int i = 0; i < o->n; i++)
	{
		if (0 == strcmp(o->keys[i], key))
			return i;
	}
	return -1;
}

zbx_jv_t	*zbx_jv_get(const zbx_jv_t *object, const char *key)
{
	int	i = jv_find(object, key);

	return -1 == i ? NULL : object->vals[i];
}

int	zbx_jv_has(const zbx_jv_t *object, const char *key)
{
	return -1 != jv_find(object, key);
}

zbx_jv_t	*zbx_jv_set(zbx_jv_t *object, const char *key, zbx_jv_t *value)
{
	int	i = jv_find(object, key);

	if (-1 != i)
	{
		zbx_jv_free(object->vals[i]);
		object->vals[i] = value;
		return value;
	}
	jv_grow(object);
	object->keys[object->n] = zbx_strdup(NULL, key);
	object->vals[object->n++] = value;
	return value;
}

zbx_jv_t	*zbx_jv_obj_at(zbx_jv_t *object, const char *key)
{
	zbx_jv_t	*v = zbx_jv_get(object, key);

	if (NULL != v && ZBX_JV_OBJ == v->type)
		return v;
	return zbx_jv_set(object, key, zbx_jv_obj());
}

zbx_jv_t	*zbx_jv_arr_at(zbx_jv_t *object, const char *key)
{
	zbx_jv_t	*v = zbx_jv_get(object, key);

	if (NULL != v && ZBX_JV_ARR == v->type)
		return v;
	return zbx_jv_set(object, key, zbx_jv_arr());
}

void	zbx_jv_del(zbx_jv_t *object, const char *key)
{
	int	i = jv_find(object, key);

	if (-1 == i)
		return;
	zbx_free(object->keys[i]);
	zbx_jv_free(object->vals[i]);
	memmove(&object->keys[i], &object->keys[i + 1], sizeof(char *) * (size_t)(object->n - i - 1));
	memmove(&object->vals[i], &object->vals[i + 1], sizeof(zbx_jv_t *) * (size_t)(object->n - i - 1));
	object->n--;
}

const char	*zbx_jv_key_at(const zbx_jv_t *object, int index)
{
	if (NULL == object || ZBX_JV_OBJ != object->type || 0 > index || index >= object->n)
		return NULL;
	return object->keys[index];
}

zbx_jv_t	*zbx_jv_val_at(const zbx_jv_t *container, int index)
{
	if (NULL == container || (ZBX_JV_OBJ != container->type && ZBX_JV_ARR != container->type) || 0 > index ||
			index >= container->n)
		return NULL;
	return container->vals[index];
}

zbx_int64_t	zbx_jv_inc(zbx_jv_t *object, const char *key, zbx_int64_t by)
{
	zbx_jv_t	*v = zbx_jv_get(object, key);

	if (NULL == v || ZBX_JV_INT != v->type)
		v = zbx_jv_set(object, key, zbx_jv_int(0));
	v->u.i += by;
	return v->u.i;
}

zbx_int64_t	zbx_jv_get_int(const zbx_jv_t *object, const char *key, zbx_int64_t def)
{
	return zbx_jv_as_int(zbx_jv_get(object, key), def);
}

const char	*zbx_jv_get_str(const zbx_jv_t *object, const char *key, const char *def)
{
	return zbx_jv_as_str(zbx_jv_get(object, key), def);
}

zbx_jv_t	*zbx_jv_push(zbx_jv_t *array, zbx_jv_t *value)
{
	jv_grow(array);
	array->vals[array->n++] = value;
	return value;
}

void	zbx_jv_remove_at(zbx_jv_t *array, int index)
{
	if (NULL == array || ZBX_JV_ARR != array->type || 0 > index || index >= array->n)
		return;
	zbx_jv_free(array->vals[index]);
	memmove(&array->vals[index], &array->vals[index + 1], sizeof(zbx_jv_t *) * (size_t)(array->n - index - 1));
	array->n--;
}

int	zbx_jv_equal(const zbx_jv_t *a, const zbx_jv_t *b)
{
	if (zbx_jv_is_null(a) || zbx_jv_is_null(b))
		return zbx_jv_is_null(a) && zbx_jv_is_null(b);
	if (a->type != b->type)
	{
		if ((ZBX_JV_INT == a->type && ZBX_JV_DBL == b->type) || (ZBX_JV_DBL == a->type && ZBX_JV_INT == b->type))
			return (ZBX_JV_INT == a->type ? (double)a->u.i : a->u.d) == (ZBX_JV_INT == b->type ?
					(double)b->u.i : b->u.d);
		return 0;
	}
	switch (a->type)
	{
		case ZBX_JV_BOOL:
			return a->u.b == b->u.b;
		case ZBX_JV_INT:
			return a->u.i == b->u.i;
		case ZBX_JV_DBL:
			return a->u.d == b->u.d;
		case ZBX_JV_STR:
			return 0 == strcmp(a->u.s, b->u.s);
		case ZBX_JV_ARR:
			if (a->n != b->n)
				return 0;
			for (int i = 0; i < a->n; i++)
			{
				if (0 == zbx_jv_equal(a->vals[i], b->vals[i]))
					return 0;
			}
			return 1;
		case ZBX_JV_OBJ:
			if (a->n != b->n)
				return 0;
			for (int i = 0; i < a->n; i++)
			{
				if (0 == zbx_jv_equal(a->vals[i], zbx_jv_get(b, a->keys[i])) || 0 == zbx_jv_has(b, a->keys[i]))
					return 0;
			}
			return 1;
		default:
			return 1;
	}
}

/* ---- dump ---- */

static void	jv_dump_str(char **out, size_t *alloc, size_t *offset, const char *s)
{
	zbx_chrcpy_alloc(out, alloc, offset, '"');
	for (; '\0' != *s; s++)
	{
		unsigned char	c = (unsigned char)*s;

		switch (c)
		{
			case '"':
				zbx_strcpy_alloc(out, alloc, offset, "\\\"");
				break;
			case '\\':
				zbx_strcpy_alloc(out, alloc, offset, "\\\\");
				break;
			case '\n':
				zbx_strcpy_alloc(out, alloc, offset, "\\n");
				break;
			case '\r':
				zbx_strcpy_alloc(out, alloc, offset, "\\r");
				break;
			case '\t':
				zbx_strcpy_alloc(out, alloc, offset, "\\t");
				break;
			default:
				if (0x20 > c)
					zbx_snprintf_alloc(out, alloc, offset, "\\u%04x", (unsigned int)c);
				else
					zbx_chrcpy_alloc(out, alloc, offset, (char)c);
		}
	}
	zbx_chrcpy_alloc(out, alloc, offset, '"');
}

static void	jv_dump(const zbx_jv_t *v, char **out, size_t *alloc, size_t *offset)
{
	if (NULL == v)
	{
		zbx_strcpy_alloc(out, alloc, offset, "null");
		return;
	}
	switch (v->type)
	{
		case ZBX_JV_NULL:
			zbx_strcpy_alloc(out, alloc, offset, "null");
			break;
		case ZBX_JV_BOOL:
			zbx_strcpy_alloc(out, alloc, offset, v->u.b ? "true" : "false");
			break;
		case ZBX_JV_INT:
			zbx_snprintf_alloc(out, alloc, offset, ZBX_FS_I64, v->u.i);
			break;
		case ZBX_JV_DBL:
			/* inf and nan (a number such as 1e999 parses to inf) are not JSON: null, so the dump parses back */
			if (!isfinite(v->u.d))
				zbx_strcpy_alloc(out, alloc, offset, "null");
			else
				zbx_snprintf_alloc(out, alloc, offset, "%.15g", v->u.d);
			break;
		case ZBX_JV_STR:
			jv_dump_str(out, alloc, offset, v->u.s);
			break;
		case ZBX_JV_ARR:
			zbx_chrcpy_alloc(out, alloc, offset, '[');
			for (int i = 0; i < v->n; i++)
			{
				if (0 != i)
					zbx_chrcpy_alloc(out, alloc, offset, ',');
				jv_dump(v->vals[i], out, alloc, offset);
			}
			zbx_chrcpy_alloc(out, alloc, offset, ']');
			break;
		case ZBX_JV_OBJ:
			zbx_chrcpy_alloc(out, alloc, offset, '{');
			for (int i = 0; i < v->n; i++)
			{
				if (0 != i)
					zbx_chrcpy_alloc(out, alloc, offset, ',');
				jv_dump_str(out, alloc, offset, v->keys[i]);
				zbx_chrcpy_alloc(out, alloc, offset, ':');
				jv_dump(v->vals[i], out, alloc, offset);
			}
			zbx_chrcpy_alloc(out, alloc, offset, '}');
			break;
	}
}

char	*zbx_jv_dump(const zbx_jv_t *value)
{
	char	*out = NULL;
	size_t	alloc = 0, offset = 0;

	jv_dump(value, &out, &alloc, &offset);
	return out;
}

/* ---- parse ---- */

static void	jv_skip(const char **p)
{
	while (' ' == **p || '\t' == **p || '\n' == **p || '\r' == **p)
		(*p)++;
}

static int	jv_hex4(const char *p, unsigned int *out)
{
	unsigned int	v = 0;

	for (int i = 0; i < 4; i++)
	{
		char	c = p[i];

		v <<= 4;
		if ('0' <= c && '9' >= c)
			v |= (unsigned int)(c - '0');
		else if ('a' <= c && 'f' >= c)
			v |= (unsigned int)(c - 'a' + 10);
		else if ('A' <= c && 'F' >= c)
			v |= (unsigned int)(c - 'A' + 10);
		else
			return FAIL;
	}
	*out = v;
	return SUCCEED;
}

static void	jv_utf8(char **out, size_t *alloc, size_t *offset, unsigned int cp)
{
	if (0x80 > cp)
		zbx_chrcpy_alloc(out, alloc, offset, (char)cp);
	else if (0x800 > cp)
	{
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0xc0 | (cp >> 6)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | (cp & 0x3f)));
	}
	else if (0x10000 > cp)
	{
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0xe0 | (cp >> 12)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | ((cp >> 6) & 0x3f)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | (cp & 0x3f)));
	}
	else
	{
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0xf0 | (cp >> 18)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | ((cp >> 12) & 0x3f)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | ((cp >> 6) & 0x3f)));
		zbx_chrcpy_alloc(out, alloc, offset, (char)(0x80 | (cp & 0x3f)));
	}
}

static char	*jv_parse_string(const char **p)
{
	char	*out = NULL;
	size_t	alloc = 0, offset = 0;

	if ('"' != **p)
		return NULL;
	(*p)++;
	zbx_strcpy_alloc(&out, &alloc, &offset, "");
	while ('"' != **p)
	{
		if ('\0' == **p)
		{
			zbx_free(out);
			return NULL;
		}
		if ('\\' != **p)
		{
			zbx_chrcpy_alloc(&out, &alloc, &offset, **p);
			(*p)++;
			continue;
		}
		(*p)++;
		switch (**p)
		{
			case '"': case '\\': case '/':
				zbx_chrcpy_alloc(&out, &alloc, &offset, **p);
				break;
			case 'b':
				zbx_chrcpy_alloc(&out, &alloc, &offset, '\b');
				break;
			case 'f':
				zbx_chrcpy_alloc(&out, &alloc, &offset, '\f');
				break;
			case 'n':
				zbx_chrcpy_alloc(&out, &alloc, &offset, '\n');
				break;
			case 'r':
				zbx_chrcpy_alloc(&out, &alloc, &offset, '\r');
				break;
			case 't':
				zbx_chrcpy_alloc(&out, &alloc, &offset, '\t');
				break;
			case 'u':
			{
				unsigned int	cp, low;

				if (SUCCEED != jv_hex4(*p + 1, &cp))
				{
					zbx_free(out);
					return NULL;
				}
				*p += 4;
				if (0xd800 <= cp && 0xdbff >= cp && '\\' == (*p)[1] && 'u' == (*p)[2] &&
						SUCCEED == jv_hex4(*p + 3, &low) && 0xdc00 <= low && 0xdfff >= low)
				{
					cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
					*p += 6;
				}
				jv_utf8(&out, &alloc, &offset, cp);
				break;
			}
			default:
				zbx_free(out);
				return NULL;
		}
		(*p)++;
	}
	(*p)++;
	return out;
}

static zbx_jv_t	*jv_parse_value(const char **p, int depth)
{
	zbx_jv_t	*v;

	if (64 < depth)
		return NULL;
	jv_skip(p);
	switch (**p)
	{
		case '{':
			v = zbx_jv_obj();
			(*p)++;
			jv_skip(p);
			if ('}' == **p)
			{
				(*p)++;
				return v;
			}
			for (;;)
			{
				char		*key;
				zbx_jv_t	*member;

				jv_skip(p);
				if (NULL == (key = jv_parse_string(p)))
					goto fail;
				jv_skip(p);
				if (':' != **p)
				{
					zbx_free(key);
					goto fail;
				}
				(*p)++;
				if (NULL == (member = jv_parse_value(p, depth + 1)))
				{
					zbx_free(key);
					goto fail;
				}
				zbx_jv_set(v, key, member);
				zbx_free(key);
				jv_skip(p);
				if (',' == **p)
				{
					(*p)++;
					continue;
				}
				if ('}' == **p)
				{
					(*p)++;
					return v;
				}
				goto fail;
			}
		case '[':
			v = zbx_jv_arr();
			(*p)++;
			jv_skip(p);
			if (']' == **p)
			{
				(*p)++;
				return v;
			}
			for (;;)
			{
				zbx_jv_t	*element = jv_parse_value(p, depth + 1);

				if (NULL == element)
					goto fail;
				zbx_jv_push(v, element);
				jv_skip(p);
				if (',' == **p)
				{
					(*p)++;
					continue;
				}
				if (']' == **p)
				{
					(*p)++;
					return v;
				}
				goto fail;
			}
		case '"':
		{
			char	*s = jv_parse_string(p);

			if (NULL == s)
				return NULL;
			v = zbx_jv_str(s);
			zbx_free(s);
			return v;
		}
		case 't':
			if (0 == strncmp(*p, "true", 4))
			{
				*p += 4;
				return zbx_jv_bool(1);
			}
			return NULL;
		case 'f':
			if (0 == strncmp(*p, "false", 5))
			{
				*p += 5;
				return zbx_jv_bool(0);
			}
			return NULL;
		case 'n':
			if (0 == strncmp(*p, "null", 4))
			{
				*p += 4;
				return zbx_jv_null();
			}
			return NULL;
		default:
		{
			const char	*start = *p;
			int		is_double = 0;
			char		*end, buf[64];
			size_t		len;

			if ('-' == **p)
				(*p)++;
			if (!('0' <= **p && '9' >= **p))
				return NULL;
			while (('0' <= **p && '9' >= **p) || '.' == **p || 'e' == **p || 'E' == **p || '+' == **p ||
					'-' == **p)
			{
				if ('.' == **p || 'e' == **p || 'E' == **p)
					is_double = 1;
				(*p)++;
			}
			len = (size_t)(*p - start);
			if (sizeof(buf) <= len)
				return NULL;
			memcpy(buf, start, len);
			buf[len] = '\0';
			if (0 == is_double)
			{
				zbx_int64_t	i;

				if (SUCCEED == jv_is_int64(buf, &i))
					return zbx_jv_int(i);
			}
			{
				double	d = strtod(buf, &end);

				if ('\0' != *end)
					return NULL;
				return zbx_jv_dbl(d);
			}
		}
	}
fail:
	zbx_jv_free(v);
	return NULL;
}

zbx_jv_t	*zbx_jv_parse(const char *json)
{
	const char	*p = json;
	zbx_jv_t	*v;

	if (NULL == json)
		return NULL;
	if (NULL == (v = jv_parse_value(&p, 0)))
		return NULL;
	jv_skip(&p);
	if ('\0' != *p)
	{
		zbx_jv_free(v);
		return NULL;
	}
	return v;
}

zbx_jv_t	*zbx_jv_parse_obj(const char *text)
{
	zbx_jv_t	*value;

	if (NULL == text || '\0' == *text || NULL == (value = zbx_jv_parse(text)))
		return zbx_jv_obj();

	if (ZBX_JV_OBJ != zbx_jv_type(value))
	{
		zbx_jv_free(value);
		return zbx_jv_obj();
	}

	return value;
}

/* PHP (string) of a string, int or bool; NULL for anything else (the callers decide what null, float, array mean) */
char	*zbx_jv_text(const zbx_jv_t *value)
{
	switch (zbx_jv_type(value))
	{
		case ZBX_JV_STR:
			return zbx_strdup(NULL, zbx_jv_as_str(value, ""));
		case ZBX_JV_INT:
			return zbx_dsprintf(NULL, ZBX_FS_I64, zbx_jv_as_int(value, 0));
		case ZBX_JV_BOOL:
			return zbx_strdup(NULL, 0 != zbx_jv_as_bool(value, 0) ? "1" : "");
		default:
			return NULL;
	}
}
