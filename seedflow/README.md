# SeedFlow: the three-phase filter

`seedflow.py` is the whole filter in one file. It uses Python 3.10+ and the standard library only. It needs no installs, no API key, no model and no service. Plug it into whatever you want.

It takes a conversation and returns the clarified intent. It also checks a response against that intent.

- **Phase 1: understand.** Works out each item's status (today, do, discuss only, later, leave alone), along with constraints, open questions, and suggestions the person never confirmed. Each one cites the turn and quote it came from.
- **Phase 2: consolidate.** Produces one statement. Later answers override earlier ones, and nothing is added that the person didn't say.
- **Phase 3: check.** Checks that every status traces to the person's own words and flags blocking conflicts. `check_output()` then verifies the finished work honored all of it.

## Command line

    python seedflow.py example.json
    python seedflow.py example.json --check "I did A and B, and also built C."
    python seedflow.py example.json --json

## In code

    from seedflow import build_packet, check_output

    packet = build_packet([
        {"role": "user", "content": "I want A, B, C, and D."},
        {"role": "assistant", "content": "Which do you need today? Any constraints on the files?"},
        {"role": "user", "content": "A and B are for today. C is an option I want to discuss. Leave D alone, and keep all original filenames."},
    ])
    print(packet.statement)
    # Do A and B today; discuss C (talk it through; do not act on it); leave D alone, and throughout: Keep all original filenames.

    prompt_for_any_model = packet.handoff()

    result = check_output(packet, model_response)
    if result.blocking:
        retry_instruction = result.correction_prompt()
