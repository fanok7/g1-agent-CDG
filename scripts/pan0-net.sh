#!/bin/sh
# Réseau Bluetooth PAN tablette (pan0, 192.168.50.0/24) — idempotent.
# - NAT : la tablette sort sur Internet par le robot (iframe Google Maps)
# - Pare-feu : depuis pan0, seuls le serveur tablette (8000), DHCP et ping sont ouverts
IPT=/usr/sbin/iptables
NET=192.168.50.0/24
sysctl -qw net.ipv4.ip_forward=1
# purge de nos règles (repérées par le commentaire) puis réécriture
for t in filter nat; do
  $IPT -t $t -S | grep -- '--comment pan0-net' | sed 's/^-A/-D/' | while read -r r; do eval $IPT -t $t $r; done
done
C="-m comment --comment pan0-net"
$IPT -t nat -A POSTROUTING -s $NET ! -o pan0 $C -j MASQUERADE
$IPT -I FORWARD 1 -i pan0 ! -o pan0 $C -j ACCEPT
$IPT -I FORWARD 1 -o pan0 -m conntrack --ctstate RELATED,ESTABLISHED $C -j ACCEPT
$IPT -A INPUT -i pan0 -m conntrack --ctstate RELATED,ESTABLISHED $C -j ACCEPT
$IPT -A INPUT -i pan0 -p udp --dport 67 $C -j ACCEPT
$IPT -A INPUT -i pan0 -p tcp --dport 8000 $C -j ACCEPT
$IPT -A INPUT -i pan0 -p icmp $C -j ACCEPT
$IPT -A INPUT -i pan0 $C -j DROP
