include ../../libs/Makefile.include

if SERVER
noinst_PROGRAMS = topology_normalize_test

TOPOLOGY_TEST_LIBS = \
	$(SERVER_GROUPED_LIBS) \
	$(MOCK_DATA_DEPS) \
	$(MOCK_TEST_DEPS)

topology_normalize_test_SOURCES = \
	topology_normalize_test.c \
	../../../src/zabbix_server/topology/topology_normalize.c \
	../../../src/zabbix_server/topology/topology_observe.c

topology_normalize_test_LDADD = $(TOPOLOGY_TEST_LIBS) @SERVER_LIBS@
topology_normalize_test_LDFLAGS = @SERVER_LDFLAGS@ $(CMOCKA_LDFLAGS) $(YAML_LDFLAGS) $(TLS_LDFLAGS) \
	-Wl,--wrap=fopen \
	-Wl,--wrap=fclose \
	-Wl,--wrap=fgets \
	-Wl,--wrap=open \
	-Wl,--wrap=lseek \
	-Wl,--wrap=close \
	-Wl,--wrap=stat \
	-Wl,--wrap=fstat \
	-Wl,--wrap=__xstat \
	-Wl,--wrap=__fxstat \
	-Wl,--wrap=connect \
	-Wl,--wrap=poll \
	-Wl,--wrap=read
topology_normalize_test_CFLAGS = \
	-I@top_srcdir@/tests \
	-I@top_srcdir@/src/zabbix_server/topology \
	-DTOPOLOGY_NORMALIZATION_CASES=\"@abs_top_srcdir@/database/topology/discovery/normalization_cases.json\" \
	$(CMOCKA_CFLAGS) $(YAML_CFLAGS) $(TLS_CFLAGS)

TOPOLOGY_NORMALIZATION_DIR = $(top_srcdir)/../topology-specs/normalization

check-local:
	TOPOLOGY_NORMALIZATION_FORMS=$(TOPOLOGY_NORMALIZATION_DIR)/port-name-forms.tsv \
	TOPOLOGY_NORMALIZATION_NAMES=$(TOPOLOGY_NORMALIZATION_DIR)/default-names.tsv \
	python3 $(top_srcdir)/database/topology/discovery/gen_port_name_forms.py --check
endif
