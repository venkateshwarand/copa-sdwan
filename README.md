# COPA: Cost-Optimized Path Aware

A network simulation framework for evaluating intelligent multi-cloud routing strategies that balance cost and performance while respecting application-specific Service Level Objectives (SLOs).

## 🎯 Overview

COPA compares three routing strategies across multiple cloud providers:

- **COST_ONLY**: Routes all traffic through the cheapest provider (ignores performance)
- **PERF_ONLY**: Routes all traffic through the lowest-latency provider (ignores cost)
- **COPA_BAL**: Intelligently routes each application based on its unique cost/performance requirements

The simulation uses **Mininet** to create a realistic network topology with 10 geographically distributed branch offices connecting to 5 cloud provider gateways.

## 📊 Key Results

Based on simulation data:
- **COPA_BAL saves ~66% vs PERF_ONLY** while maintaining 100% VoIP SLO
- Cost: $88.95/month (COPA_BAL) vs $265.35/month (PERF_ONLY)
- Achieves optimal cost-performance balance by routing latency-sensitive apps (VoIP, video) through high-performance gateways and bulk apps through cost-effective paths

## 🌟 Features

### Network Environment
- **10 branch offices** distributed across 3 US regions (California, Texas, New York)
- **5 cloud gateways**: Azure, OCI Phoenix, AWS, GCP, OCI Ashburn
- Geographic-aware latency modeling
- Realistic bandwidth constraints and network impairments (delay, jitter, loss)

### Application Types
1. **Web Traffic** (TCP) - Interactive HTTP requests
2. **Database Sync** (TCP) - Bulk data synchronization
3. **Bulk Transfer** (TCP) - Large file transfers
4. **VoIP** (UDP) - Real-time voice communication
5. **Video** (UDP) - Video conferencing

### Advanced Features
- Per-application SLO constraints (latency, jitter, packet loss)
- Bursty traffic patterns (ON/OFF cycles)
- Peak/off-peak traffic modeling
- Monthly cost projections based on realistic data volumes
- Geographic branch distribution with region-specific latency adjustments

## 📋 Requirements

### System Requirements
- **OS**: Ubuntu 20.04+ or Debian-based Linux
- **Python**: 3.6+
- **Root Access**: Required for Mininet network operations

### Dependencies

```bash
# Core tools
sudo apt-get update
sudo apt-get install -y \
    mininet \
    iperf \
    python3 \
    python3-pip \
    openvswitch-switch \
    iproute2

# Python packages
pip3 install mininet
```

## 🚀 Installation

1. **Clone the repository**
```bash
git clone https://github.com/yourusername/copa-simulation.git
cd copa-simulation
```

2. **Install dependencies**
```bash
sudo apt-get update
sudo apt-get install -y mininet iperf openvswitch-switch
```

3. **Verify Mininet installation**
```bash
sudo mn --test pingall
```

4. **Make script executable**
```bash
chmod +x COPA.py
```

## 🎮 Usage

### Basic Run

```bash
sudo python3 COPA.py
```

The simulation will:
1. Build the network topology
2. Configure routing strategies
3. Run sequential tests for each application
4. Display results and cost analysis

### Output

Results are saved to `/tmp/copa_logs/` and include:
- Per-application SLO achievement percentages
- Bandwidth measurements
- Cost calculations
- Strategy comparisons

### Monitor Real-time Progress

In a separate terminal:
```bash
tail -f /tmp/copa_logs/output3.log
```

## ⚙️ Configuration

### Key Parameters (in `COPA.py`)

#### Simulation Settings
```python
NUM_BRANCHES = 10          # Number of branch offices
NUM_TRIALS = 1             # Number of test iterations
SIM_TIME = 8               # Simulation duration per app (seconds)
```

#### Traffic Patterns
```python
TRAFFIC_PATTERN = 'peak'   # Options: 'peak', 'off-peak', 'mixed'
PEAK_MULTIPLIER = 1.0      # 100% load during peak
OFFPEAK_MULTIPLIER = 0.3   # 30% load during off-peak
```

#### Monthly Traffic Volumes
```python
MONTHLY_TRAFFIC_GB = {
    'web': 500,       # GB per month
    'dbsync': 300,
    'bulk': 2000,
    'voip': 50,
    'video': 200
}
```

#### Gateway Profiles
```python
GWS = {
    'azure': {
        'delay': '35ms',
        'jitter': '2ms',
        'loss': 0.1,        # Packet loss %
        'bw': 1000,         # Mbps
        'cost': 0.087       # USD per GB
    },
    # ... other gateways
}
```

#### Application SLOs
```python
APP = {
    'voip': {
        'proto': 'udp',
        'slo': {
            'latmax': 150,    # ms
            'jitmax': 150,    # ms
            'lossmax': 1.0    # %
        },
        'alpha': 0.90,        # Performance weight
        'beta': 0.10,         # Cost weight
        'weight': 0.10,       # Overall app weight
        'bw': '100k'          # Bandwidth
    },
    # ... other applications
}
```

### Customization Examples

**Run more trials for statistical significance:**
```python
NUM_TRIALS = 5  # Default is 1
```

**Test longer duration:**
```python
SIM_TIME = 30  # seconds per application test
```

**Add geographic variance:**
```python
BRANCH_LOCATIONS = {
    'b1': {'region': 'CA', 'delay_adjust': {...}},
    # Customize per-branch, per-gateway latency adjustments
}
```

## 📈 Understanding Results

### Strategy Output Example

```
*** STRATEGY SUMMARY: COPA_BAL ***
======================================================================
Test Data Transferred:  0.0451 GB (measured in test)
Expected Monthly Data:  3050.0 GB (assumed traffic)
Weighted Average SLO:   93.7%
VoIP SLO (primary):     100.0%
Monthly Egress Cost:    $88.95
======================================================================
```

### Cost Savings Analysis

```
COPA_BAL vs PERF_ONLY:
  Cost Savings: $176.40/month (66.5%)
  SLO Difference: -3.9% (weighted avg)
  VoIP SLO Difference: +0.0%
```

### Interpreting Metrics

- **Weighted Average SLO**: Overall SLO achievement across all apps (weighted by importance)
- **VoIP SLO**: Critical real-time application performance
- **Monthly Cost**: Projected egress costs based on expected monthly traffic
- **Test Data Transferred**: Actual bytes transmitted during simulation
- **Expected Monthly Data**: Assumed production traffic volume

## 🔧 Troubleshooting

### Common Issues

**1. `sch_htb: quantum of class` warnings**
- These are harmless warnings from traffic shaping at high bandwidth
- Does not affect simulation accuracy

**2. Port conflicts**
```bash
sudo pkill -9 iperf
sudo mn -c
```

**3. Open vSwitch issues**
```bash
sudo systemctl restart openvswitch-switch
sudo ovs-vsctl show
```

**4. Permission errors**
- Always run with `sudo`
- Mininet requires root for network namespace manipulation

**5. `iperf` not found**
```bash
sudo apt-get install -y iperf
```

### Debug Mode

Enable verbose logging:
```python
setLogLevel('debug')  # In main() function
```

### Clean Reset

If simulation hangs or behaves unexpectedly:
```bash
sudo mn -c
sudo pkill -9 iperf
sudo systemctl restart openvswitch-switch
```

## 🏗️ Architecture

### Network Topology

```
[10 Branch Offices] → [Core Switch s1] → [Gateway Switches] → [Cloud Gateways]
                                              s10, s11, s12,      azure, oci_phoenix,
                                              s13, s14            aws, gcp, oci_ashburn
                                                ↓
                                          [Internet Host]
```

### Routing Decision Process

1. **For each application**:
   - Get latency, jitter, loss for all gateways
   - Filter gateways based on SLO requirements (COPA_BAL only)
   - Calculate utility function: `U = α·(performance) + β·(cost)`
   - Select gateway with highest utility

2. **Strategy Differences**:
   - **COST_ONLY**: α=0, β=1 (no SLO filtering)
   - **PERF_ONLY**: α=1, β=0 (no SLO filtering)
   - **COPA_BAL**: Per-app α/β (with SLO filtering)

## 📊 Sample Output Structure

```
output.log (real-time)
├── Network Setup
├── Routing Strategy Building
│   ├── COST_ONLY decisions
│   ├── PERF_ONLY decisions
│   └── COPA_BAL decisions (with SLO checks)
├── Trial Execution
│   ├── Per-app test results
│   ├── Bandwidth measurements
│   ├── SLO achievement
│   └── Cost calculations
└── Final Analysis
    ├── Averaged results
    ├── Cost savings
    └── Key findings
```

## 🎓 Methodology

This simulation follows a **sequential testing approach**:
- Each application is tested in isolation to measure its true SLO performance
- Avoids traffic interference between applications
- Accurately captures per-app routing decisions
- Matches research methodology for evaluating routing strategies

## 🤝 Contributing

Contributions are welcome! Areas for enhancement:
- Additional cloud providers
- More application types
- Dynamic traffic patterns
- Machine learning-based routing
- Real-world trace integration

## 📝 License

[Your License Here]

## 📧 Contact

[Your Contact Information]

## 🙏 Acknowledgments

- Built with [Mininet](http://mininet.org/) network emulator
- Uses [iPerf](https://iperf.fr/) for traffic generation
- Inspired by multi-cloud cost optimization research

---

**Note**: This is a simulation framework. Actual cloud costs and performance may vary. Always validate with production testing before deployment.
