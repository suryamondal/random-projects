DOC := report

.PHONY: all clean distclean view

all: $(DOC).pdf

$(DOC).pdf: $(DOC).tex
	latexmk -pdf -interaction=nonstopmode -halt-on-error $(DOC).tex

view: $(DOC).pdf
	xdg-open $(DOC).pdf

clean:
	latexmk -c

distclean:
	latexmk -C
