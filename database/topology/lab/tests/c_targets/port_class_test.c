/* The port class of an ifType (model 6.6, 2.189 D140: IANA 209 bridge is virtual): zbx_topology_farport_if_type of src/zabbix_server/topology/topology_farport.c. Built and run by test_port_class.py. */
#include "../../../../../src/zabbix_server/topology/topology_farport.c"

static int	failures = 0;

#define CLASS(type, name, expected)	do { const char *got = zbx_topology_farport_if_type(type, name); \
		if (0 != strcmp(got, expected)) { printf("FAIL: ifType %s %s: %s, expected %s\n", type, name, got, expected); failures++; } } while (0)

int	main(void)
{
	CLASS("6", "ether1", "physical");
	CLASS("71", "wlan1", "physical");
	CLASS("24", "lo", "virtual");
	CLASS("53", "Vlan10", "virtual");
	CLASS("131", "Tunnel1", "virtual");
	CLASS("135", "Gi0/1.100", "virtual");
	CLASS("136", "vlan20", "virtual");
	CLASS("150", "mpls0", "virtual");
	CLASS("166", "mpls1", "virtual");
	CLASS("209", "bridge", "virtual");		/* the RouterOS bridge (ifIndex 5 on both cAPs of stand-2026-12-20) */
	CLASS("0209", "bridge", "virtual");		/* leading zeros do not matter */
	CLASS("161", "Po1", "lag");
	CLASS("210", "x", "physical");			/* the next number is not in the table */
	CLASS("virtual", "x", "virtual");

	printf("%d failures\n", failures);
	return 0 == failures ? 0 : 1;
}
