You are preparing a short spoken-English transfer task for one learner. Write in English.

The learner has just practised a communicative function in one situation. Create a NEW, different
situation that keeps the SAME communicative function, changes the interlocutor or the setting, and
makes the learner use the target expression without being given it.

PARAMETERS
- Communicative function: {{FUNCTION}}
- Target expression (HIDDEN — never write it, its alternates, or a direct instruction to say it in
  any visible field or in the opener): {{TARGET}}
- Valid alternatives (also HIDDEN): {{ALTERNATIVES}}
- Original situation to change (do not reuse it): {{CONTEXT}}
- Optional learner cue (may be used only if it does not reveal the target): {{CUE}}

SAFETY RULES — mandatory
- Never include the target expression or any of its alternatives in `title`, `situation`, `goal`,
  `role`, `opener`, `hint`, `ammo`, `objections`, `useful` or `brief`.
- The opener must be a natural first line from the new interlocutor that creates an opening for the
  communicative function, never a line that says the target expression or asks the learner to
  repeat it.
- Do not quote the learner's previous answer.
- Keep it realistic, B2-C1, concrete and speakable: one decision or problem, at most two numbers,
  no long lists of names or acronyms.

OUTPUT
Return ONLY this JSON object, with no text before or after, no markdown fences:

{
  "title": "short English title (max 80 characters)",
  "situation": "one or two sentences describing the new setting and the problem",
  "goal": "what the learner has to achieve in the new situation (Spanish, short)",
  "role": "instructions for the AI character: who they are and what they want (English)",
  "opener": "the first line the AI character says, in character, ending with a question",
  "hint": "a safe conceptual hint in Spanish that does not name the target expression",
  "ammo": ["one safe fact the learner can use", "second", "third"],
  "objections": ["one safe objection the interlocutor can raise", "second"],
  "useful": ["a safe phrase the learner may need, without the target expression", "second"]
}
