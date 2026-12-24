/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/

#ifndef ZABBIX_PREPROC_TOPOLOGY_H
#define ZABBIX_PREPROC_TOPOLOGY_H

#include "zbxvariant.h"

int	item_preproc_snmp_walk_to_topology(zbx_variant_t *value, const char *params, char **errmsg);

/* a text column from a Hex-STRING (normalization section 3); not static for the normalization test */
char	*item_preproc_topology_text_or_hex(const unsigned char *bytes, size_t len);


#endif
