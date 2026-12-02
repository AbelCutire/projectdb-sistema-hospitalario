#!/usr/bin/env bash
set -e

IP_A="172.28.0.11"
IP_B="172.28.0.12"
IP_C="172.28.0.13"

apply_node() {
    local container="$1"
    local peer1_ip="$2"
    local peer1_delay="$3"
    local peer2_ip="$4"
    local peer2_delay="$5"

    docker exec "$container" bash -c "
        tc qdisc del dev eth0 root 2>/dev/null || true
        tc qdisc add dev eth0 root handle 1: prio bands 4
        tc qdisc add dev eth0 parent 1:1 handle 10: netem delay ${peer1_delay}
        tc qdisc add dev eth0 parent 1:2 handle 20: netem delay ${peer2_delay}
        tc qdisc add dev eth0 parent 1:3 handle 30: pfifo
        tc filter add dev eth0 protocol ip parent 1:0 prio 1 u32 match ip dst ${peer1_ip}/32 flowid 1:1
        tc filter add dev eth0 protocol ip parent 1:0 prio 2 u32 match ip dst ${peer2_ip}/32 flowid 1:2
    "
}

apply_node pg-node-a "$IP_B" "10ms"   "$IP_C" "20ms"
apply_node pg-node-b "$IP_A" "10ms"   "$IP_C" "12.5ms"
apply_node pg-node-c "$IP_A" "20ms"   "$IP_B" "12.5ms"

echo "Verificando RTT entre nodos:"
docker exec pg-node-a ping -c 3 "$IP_B" | tail -n 2
docker exec pg-node-a ping -c 3 "$IP_C" | tail -n 2
docker exec pg-node-b ping -c 3 "$IP_C" | tail -n 2
