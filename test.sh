#!/bin/bash

#curl -X POST http://localhost:9999/agent/chat \
#  -H "Content-Type: application/json" \
#  -d '{"prompt":"Hello from curl"}'

  Invoke-RestMethod -Method Post -Uri "http://localhost:9999/agent/zoey/chat" -ContentType "application/json" -Body '{"prompt":"what is my name?"}'