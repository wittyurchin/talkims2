# InvenTree (the demo's inventory system) with its official MCP plugin baked in.
FROM inventree/inventree:1.7.6
RUN pip install --no-cache-dir inventree-mcp==0.4.2
# Fingerprint of the installed code. The start command collects the web UI's files only
# when it differs from the copy stored beside them on the data volume.
RUN pip freeze | sha1sum > /home/inventree/static.stamp
