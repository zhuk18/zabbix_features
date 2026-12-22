"""The host name of a Device without a host (model 2.158 §10.3, API spec §10.1; task 175 part 5): the system name without the characters that a host name can't have.
The same rule as CTopologyPrototype::hostNameFromSysname of the page (test: discovery/test_host_name.php)."""
import re


def from_sysname(sysname):
    """Removes (does not replace) every character but 0-9 a-z A-Z _ . - and the space; the spaces that are left double become one, the spaces at the ends go. '' when nothing is left."""
    name = re.sub(r'[^0-9a-zA-Z_. -]', '', sysname or '')
    return re.sub(r' {2,}', ' ', name).strip(' ')
