# Layer: Jenkins.
#
# The throwaway Jenkins controller. It is set up from jenkins.yaml and
# init.groovy, so there is nothing to click through.
FROM jenkins/jenkins:lts

USER root
# /shared passes the agent's connection secret to the triage node.
# The mounted repo belongs to another user, which Git refuses unless told it is safe.
RUN mkdir /shared && chown jenkins:jenkins /shared \
    && git config --system --add safe.directory '*'
USER jenkins

COPY plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt

# ".override" replaces the copy in the Jenkins home on every start.
COPY init.groovy /usr/share/jenkins/ref/init.groovy.d/triage.groovy.override
