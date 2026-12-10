#!/usr/bin/env python3
"""Task 167: the time of topologylink.get with selectSeverity and selectLoad on R1 (the Ports have interface items), as a Super admin and as a user of the lab who reads three switches, with one trigger in problem state (made and deleted here); 3 calls each. Needs ZBX_TOKEN. Report only, no target (D13)."""
import sys,os,json,time,subprocess,secrets
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'access_probe'))
from zapi import *
api=Api(os.environ['ZBX_TOKEN'])
def sql(q): return [l.split('\t') for l in subprocess.run(['mysql','-N','-uzabbix','zabbix','-e',q],capture_output=True,text=True,check=True).stdout.splitlines() if l]
hosts={h['host']:h['hostid'] for h in api.call('host.get',{'output':['hostid','host']})}
A=['SW16-09-ACC-2530-48G','SW17-09-ACC-2530-48G','SW18-09-ACC-2530-48G']
gid=api.call('hostgroup.create',{'name':'lab167-t-a'})['groupids'][0]
api.call('host.massadd',{'hosts':[{'hostid':hosts[n]} for n in A],'groups':[{'groupid':gid}]})
ug=api.call('usergroup.create',{'name':'lab167-ug-a','hostgroup_rights':[{'id':gid,'permission':3}]})['usrgrpids'][0]
pw=secrets.token_urlsafe(18)+'aA1!'
uid=api.call('user.create',{'username':'lab167-a','passwd':pw,'roleid':'2','usrgrps':[{'usrgrpid':ug}]})['userids'][0]
tid=api.call('token.create',{'name':'lab167-token-a','userid':uid})['tokenids'][0]
tok=api.call('token.generate',[tid])[0]['token']
trig=None
try:
    # one trigger in problem state on the item of an end Port of a link of A's switch
    s_a=sql("select d.id from topo_nodes d join topo_nodes h on h.id=d.represented_by_node_id where h.host_ref=%s"%hosts[A[0]])[0][0]
    link=api.call('topologylink.get',{'deviceids':[s_a],'active':True,'limit':1,'output':['linkid','src_portid','dst_portid','src_deviceid']},token=tok)[0]
    port=link['src_portid'] if link['src_deviceid']==s_a else link['dst_portid']
    items=api.call('topologyport.get',{'portids':[port],'selectItems':'extend','output':['portid']},token=tok)[0]['items']
    item=next(i for i in items if i['key_'].startswith('net.if.in['))
    trig=api.call('trigger.create',{'description':'lab167-sev','expression':'nodata(/%s/%s,30s)=1 or last(/%s/%s)>=0'%(A[0],item['key_'],A[0],item['key_']),'priority':4})['triggerids'][0]
    for _ in range(70):
        if api.call('problem.get',{'output':['eventid'],'objectids':[trig]},token=tok): break
        time.sleep(3)
    problems=len(api.call('problem.get',{'output':['eventid'],'objectids':[trig]}))
    print('trigger in problem state:',problems>0)
    nlinks=api.call('topologylink.get',{'countOutput':True}); nla=api.call('topologylink.get',{'countOutput':True},token=tok)
    print('links: Super admin %s, user A %s'%(nlinks,nla))
    n_items=sql("select count(*) from items where key_ like 'net.if.in[%' or key_ like 'net.if.out[%'")[0][0]
    print('interface items in/out in the database:',n_items)
    for label,params in (('selectSeverity',{'output':['linkid'],'selectSeverity':True}),('selectLoad',{'output':['linkid'],'selectLoad':'extend'}),('selectSeverity and selectLoad',{'output':['linkid'],'selectSeverity':True,'selectLoad':'extend'})):
        for who,t in (('Super admin',None),('user A',tok)):
            ts=[]
            for _ in range(3):
                x=time.time(); r=api.call('topologylink.get',params,token=t); ts.append(round(time.time()-x,2))
            sev=[l.get('severity') for l in r if 'severity' in l]
            print('  %-28s %-12s %4d links: %s s%s'%(label,who,len(r),ts,(' ; severities: %s'%sorted({str(v) for v in sev})) if sev else ''))
finally:
    if trig: api.try_call('trigger.delete',[trig])
    api.try_call('token.delete',[tid]); api.try_call('user.delete',[uid]); api.try_call('usergroup.delete',[ug]); api.try_call('hostgroup.delete',[gid])
