/* mgmt_ip and link-local addresses (model 2.186 §6.7.1, D136). Header only, so that a test can build it without the server. */
#ifndef ZABBIX_TOPOLOGY_LINKLOCAL_H
#define ZABBIX_TOPOLOGY_LINKLOCAL_H

#include <string.h>

/* what the link-local rule says about an incoming mgmt_ip against a stored non-empty one */
#define TOPOLOGY_IP_KEEP_STORED		0	/* the incoming one is link-local, the stored one is routable: never replaces it */
#define TOPOLOGY_IP_REPLACE_STORED	1	/* the incoming one is routable, the stored one is link-local: replaces it, from any source */
#define TOPOLOGY_IP_BY_SOURCE		2	/* the rule says nothing: the source rule decides (model 2.29) */

/* a link-local address (169.254.0.0/16, fe80::/10) is not a way to reach a Device; a text that is not an address is not link-local */
static inline int	topology_ip_text_link_local(const char *text)
{
	if (NULL == text)
		return 0;

	if (0 == strncmp(text, "169.254.", 8))
		return 1;

	return ('f' == text[0] || 'F' == text[0]) && ('e' == text[1] || 'E' == text[1]) && '\0' != text[2] &&
			NULL != strchr("89abAB", text[2]);
}

static inline int	topology_mgmt_ip_verdict(const char *stored, const char *incoming)
{
	int	stored_ll = topology_ip_text_link_local(stored), in_ll = topology_ip_text_link_local(incoming);

	if (0 == stored_ll && 0 != in_ll)
		return TOPOLOGY_IP_KEEP_STORED;

	if (0 != stored_ll && 0 == in_ll)
		return TOPOLOGY_IP_REPLACE_STORED;

	return TOPOLOGY_IP_BY_SOURCE;
}

#endif
