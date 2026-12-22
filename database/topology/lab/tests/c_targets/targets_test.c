/* Unit test of zbx_topology_targets_filter() (server/026): the targets of a topology-mode discovery rule. Built and run by test_topology_targets.py. */
#include "topology_targets.h"

#include "zbxcommon.h"

static int	failures = 0;

static zbx_topo_target_cand_t	*cand(zbx_uint64_t id, const char *addr1, const char *addr2)
{
	zbx_topo_target_cand_t	*c = (zbx_topo_target_cand_t *)calloc(1, sizeof(zbx_topo_target_cand_t));

	c->deviceid = id;
	c->capable = 1;
	zbx_vector_str_create(&c->addresses);

	if (NULL != addr1)
		zbx_vector_str_append(&c->addresses, strdup(addr1));
	if (NULL != addr2)
		zbx_vector_str_append(&c->addresses, strdup(addr2));

	return c;
}

static void	check(const char *name, int ok)
{
	printf("%s %s\n", 0 != ok ? "ok  " : "FAIL", name);

	if (0 == ok)
		failures++;
}

int	main(void)
{
	zbx_iprange_t		allowed[2];
	zbx_vector_ptr_t	cands;
	zbx_vector_str_t	used, out;
	zbx_topo_target_cand_t	*c;
	int			reasons[32], n = 0;

	zbx_iprange_parse(&allowed[0], "192.0.2.0/24");
	zbx_iprange_parse(&allowed[1], "198.51.100.10-20");

	zbx_vector_ptr_create(&cands);
	zbx_vector_str_create(&used);
	zbx_vector_str_create(&out);
	zbx_vector_str_append(&used, strdup("192.0.2.9"));

	zbx_vector_ptr_append(&cands, cand(1, "192.0.2.1", NULL));			/* 0: in the subnet */
	zbx_vector_ptr_append(&cands, cand(2, "203.0.113.1", NULL));			/* 1: out of the subnets */
	zbx_vector_ptr_append(&cands, cand(3, "192.0.2.9", NULL));			/* 2: a host has the address */
	c = cand(4, "192.0.2.4", NULL); c->capable = 0; zbx_vector_ptr_append(&cands, c);	/* 3: no capability */
	c = cand(5, "192.0.2.5", NULL); c->has_host = 1; zbx_vector_ptr_append(&cands, c);	/* 4: has a host */
	c = cand(6, "192.0.2.6", NULL); c->stale = 1; zbx_vector_ptr_append(&cands, c);	/* 5: stale */
	c = cand(7, "192.0.2.7", NULL); c->duplicate = 1; zbx_vector_ptr_append(&cands, c);	/* 6: duplicate candidate */
	zbx_vector_ptr_append(&cands, cand(8, NULL, NULL));				/* 7: no address */
	zbx_vector_ptr_append(&cands, cand(9, "203.0.113.2", "198.51.100.15"));	/* 8: the second address is inside */
	zbx_vector_ptr_append(&cands, cand(10, "192.0.2.1", NULL));			/* 9: the address is taken by Device 1 */
	c = cand(11, "192.0.2.11", NULL); c->no_host = 1; zbx_vector_ptr_append(&cands, c);	/* 10: the decision no_host */

	zbx_topology_targets_filter(&cands, &used, allowed, 2, &out, reasons);
	n = out.values_num;

	check("in the subnet", ZBX_TOPO_TARGET_OK == reasons[0]);
	check("out of the subnets", ZBX_TOPO_TARGET_OUTSIDE == reasons[1]);
	check("address used by a host interface", ZBX_TOPO_TARGET_ADDRESS_USED == reasons[2]);
	check("no capability", ZBX_TOPO_TARGET_NO_CAPABILITY == reasons[3]);
	check("has a host", ZBX_TOPO_TARGET_HAS_HOST == reasons[4]);
	check("stale", ZBX_TOPO_TARGET_STALE == reasons[5]);
	check("duplicate candidate", ZBX_TOPO_TARGET_DUPLICATE == reasons[6]);
	check("no address", ZBX_TOPO_TARGET_NO_ADDRESS == reasons[7]);
	check("the second address", ZBX_TOPO_TARGET_OK == reasons[8]);
	check("one address once", ZBX_TOPO_TARGET_ADDRESS_USED == reasons[9]);
	check("the decision no_host", ZBX_TOPO_TARGET_NO_HOST == reasons[10]);
	check("the targets", 2 == n && 0 == strcmp(out.values[0], "192.0.2.1") &&
			0 == strcmp(out.values[1], "198.51.100.15"));

	printf("%d failures\n", failures);

	return 0 == failures ? 0 : 1;
}
