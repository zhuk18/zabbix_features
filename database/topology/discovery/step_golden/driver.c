/*
 * Standalone driver of the two preprocessing steps of the template "Topology by SNMP": "SNMP walk to JSON" and
 * JavaScript, run by the C functions and the script engine of Zabbix. It runs them on a walk file and prints the
 * result, or "ERROR: <message>" with exit code 1.
 *
 *     topo_rows <walk-file> <columns-file> <script-file>
 *
 * columns-file holds the parameters of the first step (three lines a column: macro, OID, format), script-file the
 * script of the second one (compare.php takes both from the template file). With the environment variable
 * TOPO_MEASURE set, the time of each step, the size of the JSON between them, the memory of the script engine and
 * the peak memory of the process go to stderr.
 *
 * Built by build.sh against the libraries of the built tree.
 */

#include "zbxcommon.h"
#include "zbxvariant.h"
#include "zbxstr.h"
#include "zbxlog.h"
#include "zbxembed.h"
#include "zbxtime.h"
#include "libs/zbxpreproc/item_preproc.h"
#include "libs/zbxpreproc/preproc_snmp.h"

#include <sys/resource.h>

const char	*progname = "topo_rows";
const char	title_message[] = "topo_rows";
const char	*usage_message[] = {NULL};
const char	*help_message[] = {NULL};
unsigned char	program_type = 0;
int		CONFIG_LOG_LEVEL = 0;

static char	*read_file(const char *path)
{
	FILE	*f;
	char	*buf;
	long	size;

	if (NULL == (f = fopen(path, "rb")))
	{
		fprintf(stderr, "cannot open %s\n", path);
		exit(2);
	}

	fseek(f, 0, SEEK_END);
	size = ftell(f);
	fseek(f, 0, SEEK_SET);
	buf = (char *)zbx_malloc(NULL, (size_t)size + 1);

	if ((size_t)size != fread(buf, 1, (size_t)size, f))
		exit(2);

	buf[size] = '\0';
	fclose(f);

	return buf;
}

int	main(int argc, char **argv)
{
	char		*columns, *script, *err = NULL;
	zbx_variant_t	value, bytecode_in, bytecode_out;
	zbx_es_t	es;
	double		start, json_done, script_done;
	size_t		json_size;
	int		ret;

	if (4 != argc)
	{
		fprintf(stderr, "usage: %s <walk-file> <columns-file> <script-file>\n", argv[0]);
		return 2;
	}

	columns = read_file(argv[2]);
	script = read_file(argv[3]);
	zbx_variant_set_str(&value, read_file(argv[1]));
	zbx_variant_set_none(&bytecode_in);
	zbx_variant_set_none(&bytecode_out);
	zbx_es_init(&es);

	start = zbx_time();

	ret = item_preproc_snmp_walk_to_json(&value, columns, &err);
	json_done = zbx_time();
	json_size = SUCCEED == ret ? strlen(value.data.str) : 0;

	if (SUCCEED == ret)
		ret = item_preproc_script(&es, &value, script, 0, &bytecode_in, &bytecode_out, NULL, &err);

	script_done = zbx_time();

	if (SUCCEED == ret)
		printf("%s\n", value.data.str);
	else
		printf("ERROR: %s\n", err);

	if (NULL != getenv("TOPO_MEASURE"))
	{
		struct rusage	usage;

		getrusage(RUSAGE_SELF, &usage);
		fprintf(stderr, "json_ms=%.1f script_ms=%.1f json_bytes=%zu peak_kb=%ld\n", (json_done - start) * 1000,
				(script_done - json_done) * 1000, json_size, usage.ru_maxrss);
	}

	return SUCCEED == ret ? 0 : 1;
}
