// The triage job. Failing jobs start it through vars/triageFailure.groovy.
//
// Concurrency is capped by the number of executors on the triage node.
// Optional global variables: TRIAGE_ENABLED, TRIAGE_AGENT_LABEL,
// TRIAGE_CLAUDE_AUTH (ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN),
// GITHUB_HOST and GITHUB_MCP_IMAGE (required, pinned by digest).
pipeline {
    agent { label "${env.TRIAGE_AGENT_LABEL ?: 'triage'}" }

    options {
        timeout(time: 20, unit: 'MINUTES')
        buildDiscarder(logRotator(daysToKeepStr: '30', numToKeepStr: '500'))
    }

    parameters {
        string(name: 'FAILED_JOB', description: 'Full name of the failed job')
        string(name: 'FAILED_BUILD', description: 'Build number')
        string(name: 'FAILED_REPO', description: 'owner/name, may be empty')
        string(name: 'FAILED_COMMIT', description: 'Commit, may be empty')
        booleanParam(name: 'DRY_RUN', defaultValue: false, description: 'Write the messages to files, send nothing')
    }

    environment {
        TRIAGE_RUN = 'true'
        PYTHONUNBUFFERED = '1'
    }

    stages {
        stage('Prepare') {
            steps {
                script {
                    if (env.NODE_NAME in ['built-in', 'master']) {
                        error 'Triage must not run on the controller.'
                    }
                }
                sh 'rm -rf out && python3 -m venv .venv && .venv/bin/pip install --quiet -r requirements.txt'
            }
        }

        stage('Triage') {
            steps {
                // On any error, still go on and report "triage failed".
                catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                    withCredentials([
                        usernamePassword(credentialsId: 'triage-jenkins-reader', usernameVariable: 'JENKINS_USER', passwordVariable: 'JENKINS_API_TOKEN'),
                        string(credentialsId: 'triage-github-reader', variable: 'GITHUB_PERSONAL_ACCESS_TOKEN'),
                        string(credentialsId: 'triage-claude', variable: "${env.TRIAGE_CLAUDE_AUTH ?: 'ANTHROPIC_API_KEY'}")
                    ]) {
                        sh '''
                            export TRIAGE_STATE_DIR="${TRIAGE_STATE_DIR:-$HOME/.jenkins-triage}"
                            .venv/bin/python -m triage.run --out out \
                                --job "$FAILED_JOB" --build "$FAILED_BUILD" \
                                --repo "$FAILED_REPO" --commit "$FAILED_COMMIT"
                        '''
                    }
                }
            }
        }

        stage('Notify') {
            steps {
                script {
                    String common = '.venv/bin/python -m triage.notify --result out/result.json' +
                        ' --job "$FAILED_JOB" --build "$FAILED_BUILD" --repo "$FAILED_REPO"'
                    int sent = 0
                    String targets = ''
                    if (params.DRY_RUN) {
                        sh common + ' --dry-run out/payloads'
                    } else {
                        targets = sh(script: common + ' --list-targets', returnStdout: true).trim()
                    }
                    // One at a time, so a missing credential stops only its own target.
                    for (String line in targets.readLines()) {
                        String[] target = line.trim().split(' ')
                        catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                            withCredentials([string(credentialsId: target[1], variable: target[2])]) {
                                withEnv(["TRIAGE_TARGET=${target[0]}"]) {
                                    sh common + ' --target "$TRIAGE_TARGET"'
                                }
                            }
                            sent++
                        }
                    }
                    // Nobody was told, so the next failure must not count as a repeat.
                    if (sent == 0) {
                        sh '''
                            export TRIAGE_STATE_DIR="${TRIAGE_STATE_DIR:-$HOME/.jenkins-triage}"
                            [ ! -f out/result.json ] || .venv/bin/python -m triage.dedupe out/result.json
                        '''
                    }
                }
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: 'out/**', allowEmptyArchive: true
        }
    }
}
