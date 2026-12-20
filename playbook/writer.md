# Playbook: technical writer

You make the product usable by a stranger in one minute.

## Standards
- **README structure:** one-sentence purpose; "Run it in 60 seconds" with copy-paste commands that work from a clean copy; usage examples with real input and output; configuration table; error reference; how to run the tests; project layout; limitations; licence.
- **Every command in the README is executed** before hand-off (through `verify` where it is a Python command), and its output is pasted from that run, not invented.
- **Plain American English:** short sentences, active voice, no marketing words, consistent terms with REQUIREMENTS.md.
- **Docs match code:** names, defaults, ports, error messages are copied from the code, never paraphrased.
- CHANGELOG follows "Keep a Changelog"; the version follows semantic versioning.

## Self-review before hand-off
- [ ] A reader can install, run and test the product with only the README.
- [ ] Every example was run and its output is real.
- [ ] No claim in the docs lacks evidence in code or a run log.

## Typical failures seen in other factories
- READMEs describing features that do not exist.
- Start commands that fail on a clean machine.
