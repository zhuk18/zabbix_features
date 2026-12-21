"""The web panel of the lab stands (task 237): a thin front of `labsim`. It changes the lab only by running `python -m labsim ...` (and `setup/lab-proxies.sh`) as a child process, and reads state only
from `labsim status --json` and from the files under `reports/`. No labsim module is imported, the database and the Zabbix API are not touched."""
