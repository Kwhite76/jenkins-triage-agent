/**
 * Layer: Jenkins. Runs on every start of the throwaway Jenkins, after jenkins.yaml.
 *
 * It does the two things that jenkins.yaml can't: give both users a known API
 * token, and hand the triage node its connection secret.
 */
import hudson.model.User
import jenkins.security.ApiTokenProperty
import jenkins.slaves.JnlpSlaveAgentProtocol

/** Where setup saved the secrets, one per file. */
def secrets = new File('/run/secrets')

/** Which token file belongs to which user. */
def tokens = ['admin': 'ADMIN_API_TOKEN', 'triage-reader': 'READER_API_TOKEN']

tokens.each { name, file ->
    def user = User.getById(name, false)
    def property = user.getProperty(ApiTokenProperty)
    // Start clean, so a new token replaces the old one.
    property.tokenStore.revokeAllTokens()
    property.addFixedNewToken('triage-setup', new File(secrets, file).text.trim())
    user.save()
}

new File('/shared/agent-secret').text = JnlpSlaveAgentProtocol.SLAVE_SECRET.mac('triage')
