/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#ifndef ZABBIX_TOPOLOGY_NORMALIZE_H
#define ZABBIX_TOPOLOGY_NORMALIZE_H

#include "zbxcommon.h"
#include "zbxjson.h"

char	*zbx_topology_normalize_clean(const char *value);
char	*zbx_topology_normalize_clean_len(const char *value, size_t value_len);
char	*zbx_topology_normalize_name_key(const char *value);
char	*zbx_topology_normalize_name_key_len(const char *value, size_t value_len);
char	*zbx_topology_normalize_device_name_key(const char *value);
char	*zbx_topology_normalize_mac(const char *value, int allow_bare);
char	*zbx_topology_normalize_ip(const char *value);
int	zbx_topology_normalize_numeric_id(const char *value, int *number);
int	zbx_topology_normalize_is_placeholder_mac(const char *value);
char	*zbx_topology_normalize_cdp_device_id(const char *value, char **kind);
char	*zbx_topology_normalize_management_address(const char *entries);
char	*zbx_topology_normalize_row_json(const char *row, char **problem);
char	*zbx_topology_normalize_text_or_hex(const unsigned char *value, size_t value_len);
int	zbx_topology_normalize_port_mac(const char *mac, const char *const *port_macs, int port_macs_num, int *port_index);

#endif
