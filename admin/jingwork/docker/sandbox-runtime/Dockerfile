ARG SANDBOX_SOURCE=enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0
FROM ${SANDBOX_SOURCE}

COPY configure_ipv4.py /opt/jingwork/configure_ipv4.py
RUN python3 /opt/jingwork/configure_ipv4.py
