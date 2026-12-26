# Shortcuts for scripts/setup.sh, which also works without make. On Windows: start.cmd
.DEFAULT_GOAL := help
.PHONY: help start arms here update link clean

help:
	@echo "make start    set up the panel and a simulated arm in this folder, and open it (PORT=8001 for another port)"
	@echo "make arms     add LeRobot and PyTorch, for real arms"
	@echo "make here     use the active environment instead, which already has LeRobot"
	@echo "make update   get the newest arm-lab"
	@echo "make link     make 'armlab' work in every folder, without activating .venv"
	@echo "make clean    remove .venv; settings, datasets and models stay"

# ARGS: anything else that `armlab open` knows, for example ARGS=--choose
start:
	@sh scripts/setup.sh start $(if $(PORT),--port $(PORT)) $(ARGS)

arms here update link clean:
	@sh scripts/setup.sh $@
