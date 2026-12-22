#!/usr/bin/env python3
"""A synthetic access point for the office stand (task 175 part 4; report 171): the neighbor NA12502000654 of SW15 1/1/2, which has no host in R1, as a device that answers SNMP.

Facts as SW15 reports it (its lldpRemTable row, data/SW15-10-POE-6000-24G):
  - chassis 1e:e3:19:0c:28:d8, subtype macAddress (lldpRemChassisId)
  - sysName NA12502000654 (lldpRemSysName)
  - port id c4:63:fb:1c:1c:64, subtype macAddress, description eth0 (lldpRemPortId, lldpRemPortDesc)
  - capability stationOnly
  - the far end: SW15-10-POE-6000-24G, chassis 7c:a8:ec:7f:b9:00, port 1/1/2 (interfaceName)
Invented: sysDescr, sysObjectID, the ifIndex (1), the lab address 192.0.2.95 (the captured 192.168.131.95 is not a lab address: stand README item 4).

The device is NOT in lab-office.yaml: R1 and `--reset` stay as they were. lab/one_device_check.py starts its snmpsim process on 192.0.2.95 for the length of the check.
    gen_ap.py <stand data dir>        # writes <dir>/NA12502000654/zbxlab.snmprec
"""
import os, sys

NAME, IP = 'NA12502000654', '192.0.2.95'
CHASSIS, PORT_MAC = '1e:e3:19:0c:28:d8', 'c4:63:fb:1c:1c:64'
SW15 = {'sysname': 'SW15-10-POE-6000-24G', 'chassis': '7c:a8:ec:7f:b9:00', 'port': '1/1/2', 'ip': '192.0.2.5',
        'sysdesc': 'Aruba 6000 48G 4SFP PoE Switch'}


def hx(b): return b.hex()
def mac(s): return bytes(int(x, 16) for x in s.split(':'))
def txt(s): return s.encode().hex()


def build():
    R = {}
    def put(oid, tag, val): R[oid] = f'{oid}|{tag}|{val}'
    put('1.3.6.1.2.1.1.1.0', '4x', txt('ArubaOS (MODEL: 505), Version 8.10 (synthetic)'))
    put('1.3.6.1.2.1.1.2.0', '6', '1.3.6.1.4.1.14823.1.2.105')
    put('1.3.6.1.2.1.1.3.0', '67', '123456789')
    put('1.3.6.1.2.1.1.5.0', '4x', txt(NAME))
    put('1.3.6.1.2.1.2.1.0', '2', 1)
    ix = 1
    put(f'1.3.6.1.2.1.2.2.1.1.{ix}', '2', ix)
    put(f'1.3.6.1.2.1.2.2.1.2.{ix}', '4x', txt('eth0'))
    put(f'1.3.6.1.2.1.2.2.1.3.{ix}', '2', 6)
    put(f'1.3.6.1.2.1.2.2.1.5.{ix}', '66', 1000000000)
    put(f'1.3.6.1.2.1.2.2.1.6.{ix}', '4x', hx(mac(PORT_MAC)))
    put(f'1.3.6.1.2.1.2.2.1.7.{ix}', '2', 1)
    put(f'1.3.6.1.2.1.2.2.1.8.{ix}', '2', 1)
    for c in (10, 14, 16, 20):
        put(f'1.3.6.1.2.1.2.2.1.{c}.{ix}', '65', 0)
    put(f'1.3.6.1.2.1.31.1.1.1.1.{ix}', '4x', txt('eth0'))
    for c in (6, 10):
        put(f'1.3.6.1.2.1.31.1.1.1.{c}.{ix}', '70', 0)
    put(f'1.3.6.1.2.1.31.1.1.1.15.{ix}', '66', 1000)
    put(f'1.3.6.1.2.1.31.1.1.1.18.{ix}', '4x', '')
    L = '1.0.8802.1.1.2.1'
    put(f'{L}.3.1.0', '2', 4)
    put(f'{L}.3.2.0', '4x', hx(mac(CHASSIS)))
    put(f'{L}.3.3.0', '4x', txt(NAME))
    put(f'{L}.3.6.0', '4x', '0080')       # stationOnly enabled (bit 7)
    put(f'{L}.3.7.1.2.{ix}', '2', 3)       # port id subtype macAddress, as SW15 sees it
    put(f'{L}.3.7.1.3.{ix}', '4x', hx(mac(PORT_MAC)))
    put(f'{L}.3.7.1.4.{ix}', '4x', txt('eth0'))
    put(f'{L}.3.8.1.3.1.4.{IP}', '2', 2)
    put(f'{L}.3.8.1.4.1.4.{IP}', '2', 0)
    idx = f'0.{ix}.1'
    put(f'{L}.4.1.1.4.{idx}', '2', 4)
    put(f'{L}.4.1.1.5.{idx}', '4x', hx(mac(SW15['chassis'])))
    put(f'{L}.4.1.1.6.{idx}', '2', 5)
    put(f'{L}.4.1.1.7.{idx}', '4x', txt(SW15['port']))
    put(f'{L}.4.1.1.8.{idx}', '4x', txt(SW15['port']))
    put(f'{L}.4.1.1.9.{idx}', '4x', txt(SW15['sysname']))
    put(f'{L}.4.1.1.10.{idx}', '4x', txt(SW15['sysdesc']))
    put(f'{L}.4.2.1.3.{idx}.1.4.{SW15["ip"]}', '2', 2)
    put(f'{L}.4.2.1.4.{idx}.1.4.{SW15["ip"]}', '2', 0)
    put('1.3.6.1.4.1.99999.1.0', '2', 1)
    return [R[k] for k in sorted(R, key=lambda s: [int(p) for p in s.split('.')])]


if __name__ == '__main__':
    dst = os.path.join(sys.argv[1], NAME)
    os.makedirs(dst, exist_ok=True)
    lines = build()
    with open(os.path.join(dst, 'zbxlab.snmprec'), 'w') as f:
        f.write('\n'.join(lines) + '\n')
    print(NAME, len(lines))
