/**
 * The demo job. When its tests fail, it asks for a triage.
 */
@Library('jenkins-triage') _

pipeline {
    agent any
    stages {
        /** Run the tests. */
        stage('Test') {
            steps {
                sh 'python3 -m unittest -v test_pricing'
            }
        }
    }
    post { failure { triageFailure() } }
}
