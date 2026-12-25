# Security principles

Points marked (assumed) were inferred from the code and need the owner to confirm them.

**Protect:** voice samples and voice models, project recordings, and the files on the computer that runs the studio.

**Boundaries**

- The studio is a single-user tool for one computer. The backend listens on `127.0.0.1` only and has no sign-in, so it must never be exposed to a network.
- Treat every request, file name and pasted text as untrusted, even locally, because any website open in the browser can try to reach a local server.
- Voice samples belong to people. Keep their permission on record. The five default pandits are computer-made voices; `backend/scripts/seed_default_pandits.py` records how each was generated.
- Model weights come only from the sources named in the specification.

**Out of scope:** several users on one studio, and malware on the computer. (assumed)

**Needs the owner's approval:** opening the backend to a network, adding or publishing a voice, committing recordings or databases, and deleting projects.
