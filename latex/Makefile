DOC := report

# U8g2 library (Arduino copy) and the firmware's drawing code
U8G2    ?= $(HOME)/Arduino/libraries/U8g2/src
FW      := ../usb_timer
BUILD   := build
SCREENS := normal flash-on flash-off count-a count-b count-12 hold
PNGS    := $(SCREENS:%=$(BUILD)/%.png)

.PHONY: all screens clean distclean view

all: $(DOC).pdf

$(DOC).pdf: $(DOC).tex $(PNGS)
	latexmk -pdf -interaction=nonstopmode -halt-on-error $(DOC).tex

screens: $(PNGS)

# Render the OLED screens on the PC with the firmware's own screen.h
$(BUILD)/render: screens/render.c $(FW)/screen.h | $(BUILD)
	gcc -O1 -w -I$(U8G2) -I$(FW) $< $(U8G2)/clib/*.c -o $@

$(BUILD)/.rendered: $(BUILD)/render
	cd $(BUILD) && ./render
	touch $@

$(BUILD)/%.png: $(BUILD)/.rendered
	pnmtopng $(BUILD)/$*.ppm > $@

$(BUILD):
	mkdir -p $@

view: $(DOC).pdf
	xdg-open $(DOC).pdf

clean:
	latexmk -c

distclean:
	latexmk -C
	$(RM) -r $(BUILD)
