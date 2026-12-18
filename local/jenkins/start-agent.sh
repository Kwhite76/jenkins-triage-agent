#!/bin/sh
# Layer: Jenkins.
#
# Waits for the controller to write this node's connection secret, then connects.
# The secret is passed as a file, so it is not in the environment of any build.
while [ ! -s /shared/agent-secret ]; do
    echo "Waiting for Jenkins to write the connection secret"
    sleep 3
done
exec java -jar /usr/share/jenkins/agent.jar \
    -url http://127.0.0.1:8090/ \
    -secret @/shared/agent-secret \
    -name triage \
    -webSocket \
    -workDir /home/jenkins/agent
