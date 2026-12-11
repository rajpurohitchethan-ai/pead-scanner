#!/bin/bash
# usage: bump.sh OLD NEW  (engine, module, page versions and the ?v= query, both html files)
set -e; cd /home/claude/pead-scanner
sed -i "s/^MODULE_VERSION = \"$1\"/MODULE_VERSION = \"$2\"/" pead_plus.py
sed -i "s/^ENGINE_VERSION = \"$1\"/ENGINE_VERSION = \"$2\"/" pead_v2.py
sed -i "s/const PAGE_VERSION = '$1';/const PAGE_VERSION = '$2';/" intelligence.js
v=$(grep -o 'intelligence.js?v=[0-9]*' index.html | cut -d= -f2); sed -i "s/intelligence.js?v=$v/intelligence.js?v=$((v+1))/" index.html
cp index.html intelligence.html
grep -q "MODULE_VERSION = \"$2\"" pead_plus.py && grep -q "ENGINE_VERSION = \"$2\"" pead_v2.py && grep -q "PAGE_VERSION = '$2'" intelligence.js && echo "bumped to $2 (v=$((v+1)))"
