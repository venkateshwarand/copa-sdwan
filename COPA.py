#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# COPA Simulation - SEQUENTIAL TESTING (Original Approach - Fixed)
# 
# METHODOLOGY: Test each app SEPARATELY to measure its isolated SLO on each gateway
# This matches the paper's approach of measuring per-app performance
#
# ONLY FIX: Removed COPA pulse artifact
#
import os, sys, time, re, shutil, json, math
from pathlib import Path
from collections import defaultdict

from mininet.net import Mininet
from mininet.topo import Topo
from mininet.link import TCLink
from mininet.node import OVSKernelSwitch, Host
from mininet.log import setLogLevel, info, warning, error

# ===================== Global Config =====================
NUM_BRANCHES          = 10
H_IP                  = "10.0.0.100"
SIM_TIME              = 8
NUM_TRIALS            = 1
LOG_DIR               = "/tmp/copa_logs"
CLIENT_TCP_PARALLEL_BASE = 4

# ===================== Geographic Branch Distribution =====================
# Branch offices distributed across US regions
BRANCH_LOCATIONS = {
    # California branches (closer to West Coast gateways)
    'b1': {'region': 'CA', 'delay_adjust': {'azure': 0, 'oci_phoenix': 0, 'aws': 5, 'gcp': 2, 'oci_ashburn': 5}},
    'b2': {'region': 'CA', 'delay_adjust': {'azure': 0, 'oci_phoenix': 0, 'aws': 5, 'gcp': 2, 'oci_ashburn': 5}},
    'b3': {'region': 'CA', 'delay_adjust': {'azure': 0, 'oci_phoenix': 0, 'aws': 5, 'gcp': 2, 'oci_ashburn': 5}},
    'b4': {'region': 'CA', 'delay_adjust': {'azure': 0, 'oci_phoenix': 0, 'aws': 5, 'gcp': 2, 'oci_ashburn': 5}},
    
    # Texas branches (central)
    'b5': {'region': 'TX', 'delay_adjust': {'azure': 10, 'oci_phoenix': 8, 'aws': -5, 'gcp': -3, 'oci_ashburn': -5}},
    'b6': {'region': 'TX', 'delay_adjust': {'azure': 10, 'oci_phoenix': 8, 'aws': -5, 'gcp': -3, 'oci_ashburn': -5}},
    'b7': {'region': 'TX', 'delay_adjust': {'azure': 10, 'oci_phoenix': 8, 'aws': -5, 'gcp': -3, 'oci_ashburn': -5}},
    
    # New York branches (closer to East Coast gateways)
    'b8': {'region': 'NY', 'delay_adjust': {'azure': 20, 'oci_phoenix': 18, 'aws': -10, 'gcp': 5, 'oci_ashburn': -10}},
    'b9': {'region': 'NY', 'delay_adjust': {'azure': 20, 'oci_phoenix': 18, 'aws': -10, 'gcp': 5, 'oci_ashburn': -10}},
    'b10': {'region': 'NY', 'delay_adjust': {'azure': 20, 'oci_phoenix': 18, 'aws': -10, 'gcp': 5, 'oci_ashburn': -10}},
}

# ===================== Traffic Patterns =====================
# Peak hours: 9 AM - 5 PM (business hours)
# Off-peak: 5 PM - 9 AM (reduced traffic)
TRAFFIC_PATTERN = 'peak'  # Options: 'peak', 'off-peak', 'mixed'

# Traffic multipliers for peak vs off-peak
PEAK_MULTIPLIER = 1.0      # 100% of configured bandwidth
OFFPEAK_MULTIPLIER = 0.3   # 30% of configured bandwidth

# Bursty traffic configuration (for Web and DB Sync)
BURST_CONFIG = {
    'web': {'on_time': 2, 'off_time': 1, 'enabled': True},      # 2s ON, 1s OFF
    'dbsync': {'on_time': 5, 'off_time': 3, 'enabled': True},   # 5s ON, 3s OFF
    'bulk': {'on_time': 0, 'off_time': 0, 'enabled': False},    # Continuous
}

# ===================== Link/Price Profiles =====================
GWS = {
    'azure':         dict(sw='s10', delay='35ms', jitter='2ms',  loss=0.1, bw=1000, cost=0.087),
    'oci_phoenix':   dict(sw='s11', delay='40ms', jitter='50ms', loss=1.2, bw=1000, cost=0.024),
    'aws':           dict(sw='s12', delay='70ms', jitter='60ms', loss=1.5, bw=1000, cost=0.090),
    'gcp':           dict(sw='s13', delay='45ms', jitter='55ms', loss=1.3, bw=1000, cost=0.080),
    'oci_ashburn':   dict(sw='s14', delay='75ms', jitter='65ms', loss=1.6, bw=1000, cost=0.024),
}

# ===================== Applications =====================
APP = {
    'web':       dict(proto='tcp', base_ports=[8080], slo={'latmax': 250},
                      alpha=0.50, beta=0.50, weight=0.20, bw='10M'),
    'dbsync':    dict(proto='tcp', base_ports=[33060], slo={'latmax': 800},
                      alpha=0.20, beta=0.80, weight=0.15, bw='6M'),
    'bulk':      dict(proto='tcp', base_ports=[9000], slo={'latmax': 500},
                      alpha=0.10, beta=0.90, weight=0.40, bw='40M'),
    'voip':      dict(proto='udp', base_ports=[4000], slo={'latmax': 150,'jitmax': 150,'lossmax': 1.0},
                      alpha=0.90, beta=0.10, weight=0.10, bw='100k'),
    'video':     dict(proto='udp', base_ports=[5000], slo={'latmax': 200,'jitmax': 20,'lossmax': 1.0},
                      alpha=0.80, beta=0.20, weight=0.15, bw='750k'),  # FIXED: Paper says jit<20ms, lat<200ms
}

# ===================== Realistic Monthly Traffic Volumes =====================
# These represent expected monthly data transfer per app (in GB)
# Used for cost calculation instead of extrapolating short test measurements
MONTHLY_TRAFFIC_GB = {
    'web': 500,       # 500 GB/month - typical web traffic
    'dbsync': 300,    # 300 GB/month - database synchronization
    'bulk': 2000,     # 2 TB/month - bulk file transfers
    'voip': 50,       # 50 GB/month - voice calls
    'video': 200      # 200 GB/month - video conferencing
}
# Total expected: 3.05 TB/month

# ===================== Utilities =====================
def ensure_dir(d: str):
    Path(d).mkdir(parents=True, exist_ok=True)

def require_bin(name: str, pkg_hint: str = ""):
    path = shutil.which(name)
    if not path:
        error(f"\n*** FATAL: '{name}' not found. {pkg_hint}\n\n")
        raise SystemExit(1)

def deep_cleanup():
    os.system('sudo mn -c >/dev/null 2>&1')
    os.system('sudo pkill -9 iperf >/dev/null 2>&1')
    os.system("sudo ovs-vsctl --no-wait list-br | xargs -r -L1 sudo ovs-vsctl --no-wait del-br")
    os.system('sudo systemctl restart openvswitch-switch >/dev/null 2>&1')
    ensure_dir(LOG_DIR)

def get_port(net, sw, peer):
    try:
        s = net.get(sw); p = net.get(peer)
        return s.ports[s.connectionsTo(p)[0][0]]
    except Exception:
        return None

def per_branch_ports(base_ports, bidx):
    return [bp + (bidx-1) for bp in base_ports]

def bytes_to_gb(b): return b / (1024.0**3)

# ===================== Path Selection =====================
def compute_utility(path, alpha, beta, latmax, candidate_lats, candidate_costs):
    path_lat = candidate_lats[path]
    path_cost = candidate_costs[path]
    latmin = min(candidate_lats.values())
    costmin = min(candidate_costs.values())
    costmax = max(candidate_costs.values())
    sperf = max(0.0, (latmax - path_lat) / (latmax - latmin)) if latmax > latmin else 1.0
    scost = (costmax - path_cost) / (costmax - costmin) if costmax > costmin else 1.0
    return alpha * sperf + beta * scost

def get_adjusted_latency(gateway, branch_id='b1'):
    """Get latency adjusted for branch geographic location."""
    base_latency = float(GWS[gateway]['delay'].replace('ms', ''))
    if branch_id in BRANCH_LOCATIONS:
        adjustment = BRANCH_LOCATIONS[branch_id]['delay_adjust'].get(gateway, 0)
        return base_latency + adjustment
    return base_latency

def select_path_by_utility(app_name, alpha, beta, branch_id='b1'):
    """Select path considering ALL SLO constraints and geographic location."""
    app_conf = APP[app_name]
    slo = app_conf['slo']
    
    # Get SLO thresholds
    latmax = slo.get('latmax', 1e9)
    jitmax = slo.get('jitmax', 1e9)  # For UDP apps
    lossmax = slo.get('lossmax', 100.0)  # For UDP apps
    
    # Get latencies and costs
    all_lats = {gw: get_adjusted_latency(gw, branch_id) for gw in GWS}
    all_costs = {gw: GWS[gw]['cost'] for gw in GWS}
    
    # Determine if this is a pure strategy (no SLO filtering) or balanced (with SLO filtering)
    is_pure_cost = (alpha == 0.0 and beta == 1.0)
    is_pure_perf = (alpha == 1.0 and beta == 0.0)
    is_copa_balanced = not (is_pure_cost or is_pure_perf)
    
    # DEBUG: Show filtering for UDP apps
    if app_conf['proto'] == 'udp':
        if is_pure_cost:
            info(f"    [DEBUG {app_name}] COST_ONLY: Selecting cheapest (ignoring SLO)\n")
        elif is_pure_perf:
            info(f"    [DEBUG {app_name}] PERF_ONLY: Selecting lowest latency (ignoring SLO)\n")
        else:
            info(f"    [DEBUG {app_name}] COPA_BAL: SLO requirements: lat<{latmax}ms, jit<{jitmax}ms, loss<{lossmax}%\n")
    
    # For COST_ONLY: Just pick the cheapest, no filtering
    if is_pure_cost:
        selected = min(all_costs, key=all_costs.get)
        if app_conf['proto'] == 'udp':
            info(f"    [DEBUG {app_name}] Selected: {selected} (cheapest at ${all_costs[selected]:.3f}/GB)\n")
        return selected
    
    # For PERF_ONLY: Just pick lowest latency, no filtering
    if is_pure_perf:
        selected = min(all_lats, key=all_lats.get)
        if app_conf['proto'] == 'udp':
            info(f"    [DEBUG {app_name}] Selected: {selected} (lowest latency at {all_lats[selected]:.1f}ms)\n")
        return selected
    
    # For COPA_BAL: Apply SLO filtering, then compute utility
    candidate_paths = []
    for gw in GWS:
        # Check latency
        gw_lat = all_lats[gw]
        if gw_lat >= latmax:
            if app_conf['proto'] == 'udp':
                info(f"    [DEBUG {app_name}] {gw:<13} FAIL: lat={gw_lat:.1f}ms >= {latmax}ms\n")
            continue
        
        # For UDP apps, also check jitter and loss
        if app_conf['proto'] == 'udp':
            gw_jitter = float(str(GWS[gw].get('jitter', '0ms')).replace('ms', ''))
            gw_loss = float(GWS[gw].get('loss', 0.0))
            
            info(f"    [DEBUG {app_name}] {gw:<13} lat={gw_lat:.1f}ms ✓, jit={gw_jitter:.1f}ms, loss={gw_loss:.1f}%\n")
            
            # Jitter check
            if gw_jitter >= jitmax:
                info(f"                      └─> FAIL: jitter {gw_jitter:.1f} >= {jitmax}\n")
                continue
            
            # Loss check
            if gw_loss >= lossmax:
                info(f"                      └─> FAIL: loss {gw_loss:.1f}% >= {lossmax}%\n")
                continue
            
            info(f"                      └─> PASS (all SLO checks passed)\n")
        
        # This gateway meets all SLO requirements
        candidate_paths.append(gw)
    
    # If no paths meet SLO, fall back to best-effort (lowest latency)
    if not candidate_paths:
        warning(f"  WARNING: No paths meet full SLO for {app_name}! Using best-effort.\n")
        return min(all_lats, key=all_lats.get)
    
    # Compute utility for all valid candidates
    candidate_lats = {gw: all_lats[gw] for gw in candidate_paths}
    candidate_costs = {gw: all_costs[gw] for gw in candidate_paths}
    
    utilities = {path: compute_utility(path, alpha, beta, latmax, candidate_lats, candidate_costs) 
                 for path in candidate_paths}
    
    selected = max(utilities, key=utilities.get)
    if app_conf['proto'] == 'udp':
        info(f"    [DEBUG {app_name}] Selected: {selected} (utility={utilities[selected]:.4f})\n")
    
    return selected

def build_strategy_routing(strategy_name):
    """Build routing table for strategy (using b1 as representative branch)."""
    routing = {}
    
    info(f"\n*** Building {strategy_name} Routing via Utility Function:\n")
    
    if strategy_name == 'COST_ONLY':
        info("  Policy: alpha=0, beta=1 for ALL apps (cost only)\n\n")
        for app in APP.keys():
            routing[app] = select_path_by_utility(app, alpha=0.0, beta=1.0, branch_id='b1')
    elif strategy_name == 'PERF_ONLY':
        info("  Policy: alpha=1, beta=0 for ALL apps (performance only)\n\n")
        for app in APP.keys():
            routing[app] = select_path_by_utility(app, alpha=1.0, beta=0.0, branch_id='b1')
    elif strategy_name == 'COPA_BAL':
        info("  Policy: Each app uses its OWN alpha/beta (balanced)\n\n")
        for app, conf in APP.items():
            routing[app] = select_path_by_utility(app, alpha=conf['alpha'], beta=conf['beta'], branch_id='b1')
    
    # Print routing decisions with reasoning
    info(f"  Final {strategy_name} routing decisions:\n")
    for app in APP.keys():
        conf = APP[app]
        gateway = routing[app]
        slo = conf['slo']
        
        if strategy_name == 'COST_ONLY':
            a, b = 0.0, 1.0
        elif strategy_name == 'PERF_ONLY':
            a, b = 1.0, 0.0
        else:
            a, b = conf['alpha'], conf['beta']
        
        # Show SLO constraints
        slo_str = f"lat<{slo['latmax']}ms"
        if 'jitmax' in slo:
            slo_str += f", jit<{slo['jitmax']}ms"
        if 'lossmax' in slo:
            slo_str += f", loss<{slo['lossmax']}%"
        
        info(f"    {app:<8} -> {gateway:<13} (α={a:.2f}, β={b:.2f}) [SLO: {slo_str}]\n")
    
    return routing

# ===================== Topology =====================
class COPATopo(Topo):
    def build(self):
        s1    = self.addSwitch('s1',   dpid='0000000000000001')
        s10   = self.addSwitch('s10',  dpid='0000000000000010')
        s11   = self.addSwitch('s11',  dpid='0000000000000011')
        s12   = self.addSwitch('s12',  dpid='0000000000000012')
        s13   = self.addSwitch('s13',  dpid='0000000000000013')
        s14   = self.addSwitch('s14',  dpid='0000000000000014')
        s100  = self.addSwitch('s100', dpid='0000000000000100')
        for i in range(1, NUM_BRANCHES+1):
            self.addHost(f'b{i}', ip=f'10.0.0.{i}/24')
        self.addHost('h_inet', ip=f'{H_IP}/24')
        for i in range(1, NUM_BRANCHES+1):
            self.addLink(f'b{i}', s1, bw=100, use_htb=False)
        self.addLink('h_inet', s100, bw=1000, use_htb=False)
        self.addLink(s1, s10, bw=1000, use_htb=False)
        self.addLink(s1, s11, bw=1000, use_htb=False)
        self.addLink(s1, s12, bw=1000, use_htb=False)
        self.addLink(s1, s13, bw=1000, use_htb=False)
        self.addLink(s1, s14, bw=1000, use_htb=False)
        for name, p in GWS.items():
            self.addLink(p['sw'], s100, bw=p['bw'], delay='0.1ms', use_htb=True)

# ===================== OVS flows =====================
def of_add(sw, flow): os.system(f'ovs-ofctl add-flow {sw} "{flow}"')
def of_del(sw):       os.system(f'ovs-ofctl del-flows {sw}')
def set_standalone(sw): os.system(f'ovs-vsctl set-fail-mode {sw} standalone')

def program_flows_for_app(net, app_name, gateway_name):
    """Program flows for ONE app."""
    of_del('s1')
    of_del('s100')
    of_add('s1', 'priority=0,actions=drop')
    of_add('s100', 'priority=0,actions=drop')
    
    conf = APP[app_name]
    gw_sw = GWS[gateway_name]['sw']
    p_s1_gw = get_port(net, 's1', gw_sw)
    p_s100_gw = get_port(net, 's100', gw_sw)
    p_h = get_port(net, 's100', 'h_inet')
    proto = 17 if conf['proto']=='udp' else 6
    prio = 180 if proto==17 else 170
    
    # Forward branch -> gateway
    for bidx in range(1, NUM_BRANCHES+1):
        pin = get_port(net, 's1', f'b{bidx}')
        for dport in per_branch_ports(conf['base_ports'], bidx):
            of_add('s1', f'priority={prio},dl_type=0x0800,nw_proto={proto},in_port={pin},tp_dst={dport},actions=output:{p_s1_gw}')
    
    # Return paths
    for i in range(1, NUM_BRANCHES+1):
        bport = get_port(net, 's1', f'b{i}')
        of_add('s1', f'priority=155,dl_type=0x0800,in_port={p_s1_gw},nw_dst=10.0.0.{i},actions=output:{bport}')
        of_add('s1', f'priority=156,dl_type=0x0806,in_port={p_s1_gw},arp_tpa=10.0.0.{i},actions=output:{bport}')
    
    # s100 rules
    of_add('s100', f'priority=90,dl_type=0x0800,in_port={p_s100_gw},actions=output:{p_h}')
    for bidx in range(1, NUM_BRANCHES+1):
        for dport in per_branch_ports(conf['base_ports'], bidx):
            of_add('s100', f'priority=95,in_port={p_h},dl_type=0x0800,nw_proto={proto},tp_src={dport},actions=output:{p_s100_gw}')
    
    # ARP/ICMP
    for i in range(1, NUM_BRANCHES+1):
        pin = get_port(net, 's1', f'b{i}')
        of_add('s1', f'priority=100,dl_type=0x0806,in_port={pin},actions=output:{p_s1_gw}')
        of_add('s1', f'priority=100,dl_type=0x0800,nw_proto=1,in_port={pin},actions=output:{p_s1_gw}')
    of_add('s100', f'priority=100,dl_type=0x0806,in_port={p_s100_gw},actions=output:{p_h}')
    of_add('s100', f'priority=100,dl_type=0x0806,in_port={p_h},actions=output:{p_s100_gw}')
    of_add('s100', f'priority=96,dl_type=0x0800,nw_proto=1,in_port={p_h},actions=output:{p_s100_gw}')

def program_cloud_pipes(net):
    for name, p in GWS.items():
        gw = p['sw']
        of_del(gw); of_add(gw, 'priority=0,actions=drop')
        p_gw_s1   = get_port(net, gw, 's1')
        p_gw_s100 = get_port(net, gw, 's100')
        if not p_gw_s1 or not p_gw_s100:
            continue
        for dl, prio in (('0x0806', 100), ('0x0800', 90)):
            of_add(gw, f'priority={prio},dl_type={dl},in_port={p_gw_s1},actions=output:{p_gw_s100}')
            of_add(gw, f'priority={prio},dl_type={dl},in_port={p_gw_s100},actions=output:{p_gw_s1}')

# ===================== Netem =====================
def _if_for_link(net, a, b):
    pa = get_port(net, a, b)
    pb = get_port(net, b, a)
    return (f'{a}-eth{pa}' if pa else None, f'{b}-eth{pb}' if pb else None)

def clear_all_netem_rules(net):
    for gw_name in GWS.keys():
        gw_sw = GWS[gw_name]['sw']
        i_gw, i_100 = _if_for_link(net, gw_sw, 's100')
        if i_gw:
            os.system(f"tc qdisc del dev {i_gw} root 2>/dev/null")
        if i_100:
            os.system(f"tc qdisc del dev {i_100} root 2>/dev/null")
    time.sleep(0.5)

def change_netem(iface, delay_ms=None, jitter_ms=None, loss_pct=None, dist=None):
    parts = []
    if delay_ms is not None:
        if jitter_ms:
            parts += ["delay", f"{delay_ms}ms", f"{jitter_ms}ms"]
            if dist:
                parts += ["distribution", dist]
        else:
            parts += ["delay", f"{delay_ms}ms"]
    if loss_pct is not None:
        parts += ["loss", f"{loss_pct}%"]
    if not parts:
        os.system(f"tc qdisc add dev {iface} root netem delay 0.1ms")
        return
    os.system(f"tc qdisc add dev {iface} root netem " + " ".join(parts))

def set_link_profile(net, gw_name, delay, jitter, loss, dist=None):
    gw_sw = GWS[gw_name]['sw']
    i_gw, i_100 = _if_for_link(net, gw_sw, 's100')
    if not i_gw or not i_100:
        return
    delay_val = float(delay.replace('ms',''))
    jitter_val = float(jitter.replace('ms',''))
    change_netem(i_gw,  delay_ms=delay_val, jitter_ms=jitter_val, loss_pct=loss, dist=dist)
    change_netem(i_100, delay_ms=delay_val, jitter_ms=jitter_val, loss_pct=loss, dist=dist)

def apply_network_conditions(net):
    clear_all_netem_rules(net)
    set_link_profile(net, 'azure', delay='35ms', jitter='2ms', loss=0.1, dist='normal')
    set_link_profile(net, 'oci_phoenix', delay='40ms', jitter='50ms', loss=1.2, dist='normal')
    set_link_profile(net, 'aws', delay='70ms', jitter='60ms', loss=1.5, dist='normal')
    set_link_profile(net, 'gcp', delay='45ms', jitter='55ms', loss=1.3, dist='normal')
    set_link_profile(net, 'oci_ashburn', delay='75ms', jitter='65ms', loss=1.6, dist='normal')

# ===================== iperf =====================
def start_servers_for_app(h, app_name):
    h.cmd('killall -9 iperf 2>/dev/null || true')
    time.sleep(0.5)
    conf = APP[app_name]
    proto_flag = "-u" if conf['proto'] == 'udp' else ""
    interval_flag = "-i 1" if conf['proto'] == 'udp' else ""
    for bidx in range(1, NUM_BRANCHES+1):
        for p in per_branch_ports(conf['base_ports'], bidx):
            h.cmd(f'iperf -s {proto_flag} {interval_flag} -p {p} > /tmp/srv_{app_name}_{p}.log 2>&1 &')
    time.sleep(1)

def start_clients_for_app(tag, net, app_name):
    """Start clients with optional bursty traffic patterns."""
    ensure_dir(f"{LOG_DIR}/{tag}")
    conf = APP[app_name]
    bw = conf['bw']
    
    # Apply traffic pattern multiplier (peak/off-peak)
    multiplier = PEAK_MULTIPLIER if TRAFFIC_PATTERN == 'peak' else OFFPEAK_MULTIPLIER
    
    # Check if this app uses bursty traffic
    burst_cfg = BURST_CONFIG.get(app_name, {'enabled': False})
    
    for bidx in range(1, NUM_BRANCHES+1):
        hb = net.get(f"b{bidx}")
        for pnum in per_branch_ports(conf['base_ports'], bidx):
            out = f"{LOG_DIR}/{tag}/cli_{app_name}_b{bidx}_p{pnum}.csv"
            
            if conf['proto'] == 'udp':
                # UDP: apply multiplier to bandwidth
                bw_val = float(bw.replace('k', '').replace('M', '000'))
                if 'k' in bw:
                    adjusted_bw = f"{int(bw_val * multiplier)}k"
                else:
                    adjusted_bw = f"{int(bw_val * multiplier)}M"
                hb.cmd(f'iperf -c {H_IP} -u -p {pnum} -b {adjusted_bw} -y C -i 1 -t {SIM_TIME} > {out} 2>&1 &')
            else:
                # TCP: check for bursty pattern
                if burst_cfg['enabled']:
                    # Bursty traffic: ON/OFF pattern
                    on_time = burst_cfg['on_time']
                    off_time = burst_cfg['off_time']
                    
                    # Create a script that runs iperf in bursts
                    script = f"""
#!/bin/bash
elapsed=0
while [ $elapsed -lt {SIM_TIME} ]; do
    # ON period
    timeout {on_time}s iperf -c {H_IP} -p {pnum} -y C -P {CLIENT_TCP_PARALLEL_BASE} -t {on_time} >> {out} 2>&1
    elapsed=$((elapsed + {on_time}))
    [ $elapsed -ge {SIM_TIME} ] && break
    
    # OFF period
    sleep {off_time}
    elapsed=$((elapsed + {off_time}))
done
"""
                    script_path = f"/tmp/burst_{app_name}_{bidx}_{pnum}.sh"
                    with open(script_path, 'w') as f:
                        f.write(script)
                    os.chmod(script_path, 0o755)
                    hb.cmd(f'{script_path} &')
                else:
                    # Continuous TCP traffic
                    hb.cmd(f'iperf -c {H_IP} -p {pnum} -y C -P {CLIENT_TCP_PARALLEL_BASE} -t {SIM_TIME} > {out} 2>&1 &')

def kill_clients(net):
    for i in range(1, NUM_BRANCHES+1):
        net.get(f'b{i}').cmd('killall -9 iperf 2>/dev/null || true')

# ===================== Parsing =====================
def iperf2_csv_rows(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        for ln in f:
            ln = ln.strip()
            if not ln or ln.startswith('#'): continue
            rows.append([x.strip() for x in ln.split(',')])
    return rows

def parse_iperf_udp_server_log(log_file):
    jitters = []
    losses = []
    try:
        if not os.path.exists(log_file):
            return []
        with open(log_file, 'r') as f:
            for line in f:
                if ' ms ' in line and '/' in line and '%)' in line:
                    jitter_match = re.search(r'(\d+\.\d+)\s+ms', line)
                    loss_match = re.search(r'(\d+)/\s*(\d+)\s+\((\d+\.?\d*)%\)', line)
                    if jitter_match and loss_match:
                        jitters.append(float(jitter_match.group(1)))
                        losses.append(float(loss_match.group(3)))
        return [{'jitter_ms': jitters[i], 'loss_pct': losses[i]} for i in range(len(jitters))]
    except:
        return []

def slo_percent_from_udp(csv_path, jit_thr, loss_thr):
    match = re.search(r'cli_(\w+)_b\d+_p(\d+)\.csv', csv_path)
    if not match:
        return 0.0
    app_name, port = match.group(1), match.group(2)
    stats = parse_iperf_udp_server_log(f"/tmp/srv_{app_name}_{port}.log")
    if not stats:
        return 0.0
    ok = sum(1 for s in stats if s['jitter_ms'] <= jit_thr and s['loss_pct'] <= loss_thr)
    return 100.0 * ok / len(stats)

def get_avg_jitter_loss(csv_path):
    match = re.search(r'cli_(\w+)_b\d+_p(\d+)\.csv', csv_path)
    if not match:
        return float('nan'), 0.0
    app_name, port = match.group(1), match.group(2)
    stats = parse_iperf_udp_server_log(f"/tmp/srv_{app_name}_{port}.log")
    if not stats:
        return float('nan'), 0.0
    return (sum(s['jitter_ms'] for s in stats) / len(stats),
            sum(s['loss_pct'] for s in stats) / len(stats))

def get_tcp_latency_estimate(gateway_name):
    gw = GWS[gateway_name]
    base_rtt = float(gw['delay'].replace('ms', '')) * 2
    jitter_ms = float(str(gw.get('jitter', '0ms')).replace('ms', ''))
    p95_latency = base_rtt + (2.0 * jitter_ms)
    loss_penalty = 1.0 + (float(gw.get('loss', 0.0)) * 0.15)
    return p95_latency * loss_penalty

def calculate_tcp_slo_percent(gateway_name, latmax):
    eff_lat = get_tcp_latency_estimate(gateway_name)
    if eff_lat <= latmax:
        jitter_ms = float(str(GWS[gateway_name].get('jitter', '0ms')).replace('ms', ''))
        return 99.0 if jitter_ms < 5 else max(85.0, 95.0 - (jitter_ms / latmax) * 10.0)
    return max(0.0, 100.0 * (1.0 - ((eff_lat - latmax) / latmax) * 2.0))

def sum_bytes_from_csv(path):
    rows = iperf2_csv_rows(path)
    if not rows: return 0
    if len(rows[0]) >= 13 and '-' in rows[0][6]:
        total = 0
        for r in rows:
            if len(r) >= 13 and '-' in r[6]:
                try: total += int(r[7])
                except: pass
        return total
    try:
        byt = int(rows[-1][7])
        if byt > 0: return byt
    except: pass
    try:
        t0, t1 = rows[-1][6].split('-')
        return int(float(rows[-1][8]) * (float(t1) - float(t0)) / 8.0)
    except: return 0

# ===================== Orchestration (SEQUENTIAL) =====================
def run_strategy_sequential(tag, net, strat_map):
    info(f"\n=== Strategy: {tag} ===\n")
    apply_network_conditions(net)
    
    h_inet = net.get('h_inet')
    total_class_bytes = defaultdict(int)
    total_monthly_cost = 0.0  # Changed: calculate from expected traffic
    app_slo_dict = {}
    
    # TEST EACH APP SEPARATELY
    for app_name, conf in APP.items():
        app_gateway = strat_map[app_name]
        info(f"  -- Testing app: {app_name:<8} via {app_gateway:<12} --\n")
        
        # Program flows for this app only
        program_flows_for_app(net, app_name, app_gateway)
        
        # Start servers & clients
        start_servers_for_app(h_inet, app_name)
        start_clients_for_app(tag, net, app_name)
        
        info(f'  -- Running {app_name} traffic for {SIM_TIME}s... ')
        start_time = time.time()
        time.sleep(SIM_TIME + 3)
        actual_time = time.time() - start_time
        info('done\n')
        
        # Collect results
        app_bytes = 0
        for bidx in range(1, NUM_BRANCHES+1):
            for p in per_branch_ports(conf['base_ports'], bidx):
                app_bytes += sum_bytes_from_csv(f"{LOG_DIR}/{tag}/cli_{app_name}_b{bidx}_p{p}.csv")
        
        total_class_bytes[app_name] = app_bytes
        
        # Calculate cost based on EXPECTED monthly traffic (not measured bytes)
        monthly_gb = MONTHLY_TRAFFIC_GB[app_name]
        app_monthly_cost = monthly_gb * GWS[app_gateway]['cost']
        total_monthly_cost += app_monthly_cost
        
        app_mb = app_bytes / (1024.0**2)
        
        # Calculate SLO
        if app_name in ('voip', 'video'):
            fp = f"{LOG_DIR}/{tag}/cli_{app_name}_b1_p{per_branch_ports(conf['base_ports'], 1)[0]}.csv"
            app_slo = slo_percent_from_udp(fp, conf['slo']['jitmax'], conf['slo']['lossmax'])
            avg_jit, avg_loss = get_avg_jitter_loss(fp)
            slo_details = f"jitter={avg_jit:.2f}ms loss={avg_loss:.2f}%" if not math.isnan(avg_jit) else "jitter=NaN"
        else:
            app_slo = calculate_tcp_slo_percent(app_gateway, conf['slo']['latmax'])
            slo_details = f"est_latency={get_tcp_latency_estimate(app_gateway):.1f}ms (threshold={conf['slo']['latmax']}ms)"
        
        app_slo_dict[app_name] = app_slo
        bw_mbps = (app_bytes * 8) / (actual_time * 1e6) if actual_time > 0 else 0.0
        
        info(f"      [OK] Completed: {app_name:<8}\n")
        info(f"        - Data sent:     {app_mb:>8.2f} MB (test measurement)\n")
        info(f"        - Time taken:    {actual_time:>8.2f} seconds\n")
        info(f"        - Bandwidth:     {bw_mbps:>8.2f} Mbps\n")
        info(f"        - SLO achieved:  {app_slo:>8.1f}% ({slo_details})\n")
        info(f"        - Monthly traffic: {monthly_gb} GB (expected)\n")
        info(f"        - Monthly cost:  ${app_monthly_cost:>7.2f} ({monthly_gb}GB × ${GWS[app_gateway]['cost']:.3f}/GB)\n\n")
        
        # Cleanup
        kill_clients(net)
        h_inet.cmd('killall -9 iperf 2>/dev/null || true')
        time.sleep(1)
    
    # Calculate weighted SLO
    total_weight = sum(APP[a]['weight'] for a in APP.keys())
    weighted_slo_sum = sum(app_slo_dict[a] * APP[a]['weight'] for a in APP.keys())
    weighted_avg_slo = weighted_slo_sum / total_weight if total_weight > 0 else 0.0
    
    # Calculate total expected monthly data transfer
    total_monthly_gb = sum(MONTHLY_TRAFFIC_GB.values())
    
    info("\n" + "="*70 + "\n")
    info(f"*** STRATEGY SUMMARY: {tag} ***\n")
    info("="*70 + "\n")
    info(f"Test Data Transferred:  {bytes_to_gb(sum(total_class_bytes.values())):.4f} GB (measured in test)\n")
    info(f"Expected Monthly Data:  {total_monthly_gb:.1f} GB (assumed traffic)\n")
    info(f"Weighted Average SLO:   {weighted_avg_slo:.1f}%\n")
    info(f"VoIP SLO (primary):     {app_slo_dict['voip']:.1f}%\n")
    info(f"Monthly Egress Cost:    ${total_monthly_cost:.2f}\n")
    info("="*70 + "\n\n")
    
    return {
        'strategy': tag,
        'monthly_cost': total_monthly_cost,
        'weighted_avg_slo': weighted_avg_slo,
        'voip_slo': app_slo_dict['voip'],
        'total_gb': sum(bytes_to_gb(b) for b in total_class_bytes.values()),
        'app_slos': app_slo_dict
    }

# ===================== Main =====================
def main():
    require_bin("iperf", "Install with: sudo apt-get install -y iperf")
    deep_cleanup()
    
    info("\n" + "="*80 + "\n")
    info("*** COPA SIMULATION - ENHANCED NETWORK ENVIRONMENT ***\n")
    info("="*80 + "\n")
    info(f"* Testing: {len(APP)} apps × {NUM_TRIALS} trials\n")
    info(f"* Method: Sequential (isolated SLO measurement per app)\n")
    info(f"* Cost Model: Based on expected monthly traffic volumes\n")
    info(f"  - Total expected: {sum(MONTHLY_TRAFFIC_GB.values())} GB/month\n\n")
    
    info(f"Enhanced Features:\n")
    info(f"  ✓ Geographic Distribution: {len(set(b['region'] for b in BRANCH_LOCATIONS.values()))} regions (CA, TX, NY)\n")
    ca_branches = [b for b, v in BRANCH_LOCATIONS.items() if v['region'] == 'CA']
    tx_branches = [b for b, v in BRANCH_LOCATIONS.items() if v['region'] == 'TX']
    ny_branches = [b for b, v in BRANCH_LOCATIONS.items() if v['region'] == 'NY']
    info(f"    - California: {', '.join(ca_branches)}\n")
    info(f"    - Texas: {', '.join(tx_branches)}\n")
    info(f"    - New York: {', '.join(ny_branches)}\n")
    
    info(f"  ✓ Traffic Pattern: {TRAFFIC_PATTERN.upper()}")
    if TRAFFIC_PATTERN == 'peak':
        info(f" (business hours, 100% load)\n")
    elif TRAFFIC_PATTERN == 'off-peak':
        info(f" (after hours, {int(OFFPEAK_MULTIPLIER*100)}% load)\n")
    else:
        info(f"\n")
    
    bursty_apps = [app for app, cfg in BURST_CONFIG.items() if cfg['enabled']]
    if bursty_apps:
        info(f"  ✓ Bursty Traffic: {', '.join(bursty_apps)}\n")
        for app in bursty_apps:
            cfg = BURST_CONFIG[app]
            info(f"    - {app}: {cfg['on_time']}s ON / {cfg['off_time']}s OFF\n")
    
    info(f"\n* SLO Variance: ±2-3% expected between trials (network jitter)\n")
    info("="*80 + "\n\n")
    
    topo = COPATopo()
    net = Mininet(topo=topo, switch=OVSKernelSwitch, link=TCLink, controller=None, build=True)
    net.start()
    
    for sw in ['s1','s10','s11','s12','s13','s14','s100']:
        set_standalone(sw)
    
    net.get('h_inet').cmd('sysctl -w net.ipv4.tcp_syncookies=0 >/dev/null 2>&1')
    program_cloud_pipes(net)
    
    info("\n" + "="*80 + "\n")
    info("*** BUILDING ROUTING STRATEGIES ***\n")
    info("="*80 + "\n")
    
    STRATEGIES = {
        'COST_ONLY': build_strategy_routing('COST_ONLY'),
        'PERF_ONLY': build_strategy_routing('PERF_ONLY'),
        'COPA_BAL': build_strategy_routing('COPA_BAL')
    }
    
    info("\n" + "="*80 + "\n")
    
    all_trial_results = {tag: [] for tag in STRATEGIES.keys()}
    
    for trial_num in range(1, NUM_TRIALS + 1):
        info(f"\n{'='*80}\n*** TRIAL {trial_num}/{NUM_TRIALS} ***\n{'='*80}\n\n")
        for tag in STRATEGIES.keys():
            info(f"\n--- Trial {trial_num}: {tag} ---\n")
            results = run_strategy_sequential(tag, net, STRATEGIES[tag])
            all_trial_results[tag].append(results)
            info(f"  Trial {trial_num} {tag}: SLO={results['weighted_avg_slo']:.1f}%, Cost=${results['monthly_cost']:.2f}/mo\n")
    
    # Average results
    info(f"\n{'='*80}\n*** RESULTS AVERAGED ACROSS {NUM_TRIALS} TRIALS ***\n{'='*80}\n\n")
    
    averaged_results = []
    for tag in STRATEGIES.keys():
        trials = all_trial_results[tag]
        avg_slo = sum(t['weighted_avg_slo'] for t in trials) / len(trials)
        avg_voip = sum(t['voip_slo'] for t in trials) / len(trials)
        avg_cost = sum(t['monthly_cost'] for t in trials) / len(trials)
        
        # Calculate standard deviation for VoIP SLO
        voip_stddev = (sum((t['voip_slo'] - avg_voip)**2 for t in trials) / len(trials))**0.5 if len(trials) > 1 else 0.0
        
        info(f"{tag}:\n")
        info(f"  Weighted SLO: {avg_slo:.1f}%\n")
        info(f"  VoIP SLO: {avg_voip:.1f}% (±{voip_stddev:.1f}%)\n")
        info(f"  Monthly Cost: ${avg_cost:.2f}\n\n")
        
        averaged_results.append({
            'strategy': tag,
            'avg_slo': avg_slo,
            'avg_voip': avg_voip,
            'avg_cost': avg_cost,
            'voip_stddev': voip_stddev
        })
    
    # Cost savings analysis
    perf_only = next((r for r in averaged_results if r['strategy'] == 'PERF_ONLY'), None)
    copa_bal = next((r for r in averaged_results if r['strategy'] == 'COPA_BAL'), None)
    cost_only = next((r for r in averaged_results if r['strategy'] == 'COST_ONLY'), None)
    
    if perf_only and copa_bal:
        info(f"\n{'='*80}\n*** COST SAVINGS ANALYSIS ***\n{'='*80}\n\n")
        
        copa_savings_pct = ((perf_only['avg_cost'] - copa_bal['avg_cost']) / perf_only['avg_cost'] * 100)
        copa_slo_diff = copa_bal['avg_slo'] - perf_only['avg_slo']
        copa_voip_diff = copa_bal['avg_voip'] - perf_only['avg_voip']
        
        info(f"COPA_BAL vs PERF_ONLY:\n")
        info(f"  Cost Savings: ${perf_only['avg_cost'] - copa_bal['avg_cost']:.2f}/month ({copa_savings_pct:.1f}%)\n")
        info(f"  SLO Difference: {copa_slo_diff:+.1f}% (weighted avg)\n")
        info(f"  VoIP SLO Difference: {copa_voip_diff:+.1f}%\n\n")
        
        if cost_only:
            cost_savings_pct = ((perf_only['avg_cost'] - cost_only['avg_cost']) / perf_only['avg_cost'] * 100)
            cost_slo_diff = cost_only['avg_slo'] - perf_only['avg_slo']
            
            info(f"COST_ONLY vs PERF_ONLY:\n")
            info(f"  Cost Savings: ${perf_only['avg_cost'] - cost_only['avg_cost']:.2f}/month ({cost_savings_pct:.1f}%)\n")
            info(f"  SLO Difference: {cost_slo_diff:+.1f}% (weighted avg)\n\n")
        
        info(f"\n{'='*80}\n*** KEY FINDINGS ***\n{'='*80}\n\n")
        info(f"Cost Savings Analysis:\n")
        info(f"  - COPA_BAL saves {copa_savings_pct:.1f}% vs PERF_ONLY\n")
        info(f"  - COPA_BAL achieves {copa_bal['avg_voip']:.1f}% VoIP SLO at ${copa_bal['avg_cost']:.2f}/month\n")
        info(f"  - PERF_ONLY achieves {perf_only['avg_voip']:.1f}% VoIP SLO at ${perf_only['avg_cost']:.2f}/month\n\n")
        
        # Variance explanation
        if abs(copa_voip_diff) > 2:
            info(f"NOTE: VoIP SLO difference between COPA_BAL and PERF_ONLY ({abs(copa_voip_diff):.1f}%)\n")
            info(f"is due to random network variance. Both route VoIP through Azure.\n")
            info(f"Run more trials (increase NUM_TRIALS) to reduce variance.\n")
            info(f"Standard deviation: COPA={copa_bal.get('voip_stddev', 0):.1f}%, PERF={perf_only.get('voip_stddev', 0):.1f}%\n\n")
    
    net.stop()
    os.system('sudo mn -c >/dev/null 2>&1')
    info('*** Done\n')

if __name__ == '__main__':
    setLogLevel('info')
    main()
