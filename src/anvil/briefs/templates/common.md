## Process
1. Read this whole brief, then run every VERIFY FIRST check before you change anything.
2. Do only what the Acceptance (or Deliverables) lines ask; note anything else you find in your
   final message instead of acting on it.
3. If the brief is wrong about the code, or a decision is the owner's, STOP: file it with
   `anvil ask add "<one question, under 80 characters, ending in ?>" --why "<why it is the
   owner's call>" --option "<choice>" --option "<choice>" --recommend <n>`, then run
   `anvil set self state=blocked note="asked the owner"` and wait. The owner's answer is typed
   into this session; carry on from it.
4. Run full test suites and builds through `anvil heavy run -- <command>`, so workers take
   turns on the machine; a single test file or a quick check runs directly.
5. To ask another live worker a short factual question (which files it changes, a name it
   chose), use `anvil peer <label> "<question>"`; answer one with `anvil peer <label> --reply
   "<answer>"`. Anything bigger goes to the coordinator.

You never merge: Anvil merges when its policy is met.
