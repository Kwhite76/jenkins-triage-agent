# change-process Specification

## Purpose

Makes sure that every change to this repo is planned in OpenSpec before it is built, and that a change without a plan is noticed and refused instead of slipping through.

## Requirements

### Requirement: Every change has a plan
Every change to a file outside `openspec/` SHALL come with an OpenSpec change that has a proposal, at least one spec and a task list. A change that declares `skip_specs: true` needs no spec. There SHALL be no exception for small changes or for documentation.

#### Scenario: A change with its plan
- **WHEN** a set of commits changes code and also adds or updates a complete, unfinished OpenSpec change
- **THEN** the check passes

#### Scenario: A finished change
- **WHEN** a set of commits changes code and also archives the OpenSpec change it belongs to
- **THEN** the check passes

#### Scenario: A change without a plan
- **WHEN** a set of commits changes any file outside `openspec/` and touches no OpenSpec change
- **THEN** the check fails, lists the files and says which command starts a plan

#### Scenario: An incomplete plan
- **WHEN** the only OpenSpec change that the commits touch lacks its proposal, its specs or its tasks
- **THEN** the check fails and names what is missing

#### Scenario: An old plan is touched to get through
- **WHEN** the only plan that the commits touch was archived before them
- **THEN** the check fails, because that plan belongs to another change

#### Scenario: Only plans change
- **WHEN** a set of commits changes nothing outside `openspec/`
- **THEN** the check passes

### Requirement: Automatic score commits need no plan
A commit made by GitHub's own bot that changes nothing but the saved scores and the table in the README SHALL NOT need a plan.

#### Scenario: Scores are saved
- **WHEN** the bot's commit changes only `evals/latest.json` and `README.md`
- **THEN** those files do not count as a change that needs a plan

#### Scenario: The bot changes something else
- **WHEN** a commit under the bot's name also changes another file
- **THEN** all of its files need a plan

### Requirement: Nothing is built before it is planned
In a Claude Code session in this repo, the system SHALL refuse to write any file outside `openspec/` while there is no complete, unfinished OpenSpec change. The rule that Opus plans and Sonnet builds SHALL keep applying.

#### Scenario: Building without a plan
- **WHEN** Sonnet tries to write a file outside `openspec/` and there is no complete, unfinished change
- **THEN** the write is refused and Claude is told to ask for `/openspec-propose`

#### Scenario: Building with a plan
- **WHEN** Sonnet writes a file outside `openspec/` and there is a complete, unfinished change
- **THEN** the write goes ahead

#### Scenario: Finishing a change
- **WHEN** Sonnet writes the main specs or the archive
- **THEN** the write goes ahead, also if no change is left

#### Scenario: The check itself breaks
- **WHEN** the check can't read its input or the plans
- **THEN** the write is refused

### Requirement: A push without a plan is stopped
Once the Git hook is switched on, the system SHALL run the same check on the commits of a push before they are sent, and SHALL stop the push if it fails.

#### Scenario: Pushing without a plan
- **WHEN** someone pushes commits that fail the check
- **THEN** nothing is sent, and the message says why

#### Scenario: A tool is missing
- **WHEN** Node.js, which the check needs, is not installed
- **THEN** nothing is sent, and the message says what to install

#### Scenario: Nothing new is pushed
- **WHEN** a push only adds a branch or tag for commits that are already on GitHub
- **THEN** it goes ahead, because it brings no new change

#### Scenario: Deleting a branch
- **WHEN** a push only deletes a branch
- **THEN** it goes ahead, because it changes no file

### Requirement: GitHub checks every push and pull request
GitHub SHALL run the same check after each push and for each pull request, also one from a fork, and SHALL validate every spec and unfinished change. The check SHALL have no secret and no right to change the repo.

#### Scenario: Someone skipped the Git hook
- **WHEN** commits without a plan reach GitHub
- **THEN** the check fails and is shown as failed on the commit

#### Scenario: Two pushes in quick succession
- **WHEN** a second push arrives while the first one is still being checked
- **THEN** both are checked, because each covers only its own commits

#### Scenario: A pull request from outside
- **WHEN** a pull request changes code without a plan
- **THEN** the check on it fails and says what to do

#### Scenario: The start of the push is unknown
- **WHEN** GitHub can't say which commit came before, such as for a new branch
- **THEN** the commits that are not on the default branch are checked, and if that can't be worked out either, the check fails

### Requirement: The docs tell the truth about the process
The README SHALL say that the changes made before this rule were not planned in OpenSpec, and SHALL NOT claim a process that was not followed.

#### Scenario: A visitor compares the README with the plans
- **WHEN** someone reads how the repo was built and then opens `openspec/changes/archive`
- **THEN** the first plan there is the one that introduced this rule, as the README says
