"""The assistant of the arm-lab panel. The agent starts this process and talks to it over stdin and
stdout, one JSON object on each line (docs/protocol.md of arm-lab). It keeps nothing: every turn
brings the whole chat along, and only what is new goes back."""
