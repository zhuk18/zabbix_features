/* mgmt_ip and link-local addresses (model 2.186 §6.7.1, D136), the rule of src/zabbix_server/topology/topology_linklocal.h. Built and run by test_linklocal.py.
 * apply() is the decision of zbx_topology_identify_device for mgmt_ip on a Device without a reporter: empty stored value is filled, the link-local verdict first,
 * then the source rule (model 2.29: a stored lldp value stays unless the incoming row is lldp). */
#include "topology_linklocal.h"

#include <stdio.h>
#include <string.h>

static int	failures = 0;

#define CHECK(condition, text)	do { if (!(condition)) { printf("FAIL: %s\n", text); failures++; } } while (0)

static void	apply(char *stored, const char *incoming, const char *row_source)
{
	if ('\0' == *stored)
	{
		strcpy(stored, incoming);
		return;
	}

	switch (topology_mgmt_ip_verdict(stored, incoming))
	{
		case TOPOLOGY_IP_KEEP_STORED:
			return;
		case TOPOLOGY_IP_REPLACE_STORED:
			strcpy(stored, incoming);
			return;
	}

	if (0 == strcmp(row_source, "lldp"))
		strcpy(stored, incoming);
}

int	main(void)
{
	char	ip[64];

	CHECK(topology_ip_text_link_local("fe80::4a8f:5aff:fef2:777a"), "fe80:: is link-local");
	CHECK(topology_ip_text_link_local("FE80::1"), "FE80:: is link-local");
	CHECK(topology_ip_text_link_local("febf::1"), "febf:: is in fe80::/10");
	CHECK(!topology_ip_text_link_local("fec0::1"), "fec0:: is not");
	CHECK(topology_ip_text_link_local("169.254.1.2"), "169.254.x.x is link-local");
	CHECK(!topology_ip_text_link_local("10.88.0.12"), "10.88.0.12 is routable");
	CHECK(!topology_ip_text_link_local("fd00::1"), "a ULA is routable");
	CHECK(!topology_ip_text_link_local("2001:db8::1"), "a global IPv6 is routable");
	CHECK(!topology_ip_text_link_local("sw1"), "text is not link-local");
	CHECK(!topology_ip_text_link_local(""), "empty is not link-local");
	CHECK(!topology_ip_text_link_local(NULL), "NULL is not link-local");

	/* the LLDP row gives fe80::, the mndp row gives the IPv4: the IPv4 stays, in both orders of the rows */
	ip[0] = '\0';
	apply(ip, "fe80::4a8f:5aff:fef2:777a", "lldp");
	apply(ip, "10.88.0.12", "mndp");
	CHECK(0 == strcmp(ip, "10.88.0.12"), "lldp fe80, then mndp IPv4: the IPv4");

	ip[0] = '\0';
	apply(ip, "10.88.0.12", "mndp");
	apply(ip, "fe80::4a8f:5aff:fef2:777a", "lldp");
	CHECK(0 == strcmp(ip, "10.88.0.12"), "mndp IPv4, then lldp fe80: the IPv4");

	/* a routable address of lldp still replaces another routable one, a routable mndp one does not replace a routable lldp one (model 2.29) */
	strcpy(ip, "10.0.0.1");
	apply(ip, "10.0.0.2", "mndp");
	CHECK(0 == strcmp(ip, "10.0.0.1"), "mndp does not replace a routable stored value");
	apply(ip, "10.0.0.3", "lldp");
	CHECK(0 == strcmp(ip, "10.0.0.3"), "lldp replaces a routable stored value");

	/* a link-local 169.254 address likewise */
	strcpy(ip, "169.254.144.93");
	apply(ip, "10.0.0.2", "cdp");
	CHECK(0 == strcmp(ip, "10.0.0.2"), "a routable cdp address replaces a link-local one");
	apply(ip, "169.254.1.1", "lldp");
	CHECK(0 == strcmp(ip, "10.0.0.2"), "a link-local address does not replace a routable one");

	printf("%d failures\n", failures);

	return 0 != failures;
}
