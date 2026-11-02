# Plain GNU make replacement for the upstream reggaefile.d (same targets, same
# library split, no -Werror, no LTO, -O2). Run inside the work copy's src/.
CXX ?= g++
OPT ?= -O2 -g0
INC_ALL = -Ihydra/include -isystem hydra/lib-include -Ihydra_graphics/include -isystem hydra_graphics/lib-include \
          -Ihydra_network/include -Ihydra_physics/include -Ihydra_sound/include -isystem glm-inc -isystem /usr/include/bullet
CXXFLAGS = $(OPT) -std=c++17 -fPIC -DBT_THREADSAFE -w -fpermissive $(INC_ALL)
OUT = build
RPATH = -Wl,-rpath,'$$ORIGIN'

src = $(shell find $(1) -name '*.cpp' -o -name '*.c' | grep -v '/\.')
obj = $(patsubst %,$(OUT)/%.o,$(call src,$(1)))

HYDRA_O = $(call obj,hydra/src)
GFX_O = $(call obj,hydra_graphics/src)
NET_O = $(call obj,hydra_network/src)
PHY_O = $(call obj,hydra_physics/src)
SND_O = $(call obj,hydra_sound/src)
BAR_O = $(call obj,barcode/src)
SRV_O = $(call obj,server/src)

all: barcodegame barcodeserver

glm-inc/glm:
	mkdir -p glm-inc && ln -sfn ../include/glm glm-inc/glm

$(OUT)/hydra/%.o: DEF=-DHYDRA_BASE_EXPORTS
$(OUT)/hydra_graphics/%.o: DEF=-DHYDRA_GRAPHICS_EXPORTS
$(OUT)/hydra_network/%.o: DEF=-DHYDRA_NETWORK_EXPORTS
$(OUT)/hydra_physics/%.o: DEF=-DHYDRA_PHYSICS_EXPORTS
$(OUT)/hydra_sound/%.o: DEF=-DHYDRA_SOUND_EXPORTS
$(OUT)/barcode/%.o: DEF=-DBARCODE_EXPORTS -Ibarcode/include
$(OUT)/server/%.o: DEF=-DSERVER_EXPORTS -Iserver/include

$(OUT)/%.cpp.o: %.cpp | glm-inc/glm
	@mkdir -p $(dir $@)
	$(CXX) -c $(DEF) $(CXXFLAGS) $< -o $@
$(OUT)/%.c.o: %.c | glm-inc/glm
	@mkdir -p $(dir $@)
	$(CXX) -c $(DEF) $(CXXFLAGS) $< -o $@

libhydra.so: $(HYDRA_O)
	$(CXX) -shared $^ -o $@ -lm -ldl -lSDL2
libhydra_graphics.so: $(GFX_O) libhydra.so
	$(CXX) -shared $(GFX_O) -o $@ -L. $(RPATH) -lhydra -ldl -lGL -lSDL2 -lSDL2_image -lSDL2_ttf -lSDL2_mixer
libhydra_physics.so: $(PHY_O) libhydra_graphics.so
	$(CXX) -shared $(PHY_O) -o $@ -L. $(RPATH) -lhydra -lhydra_graphics -lSDL2 -lBulletSoftBody -lBulletDynamics -lBulletCollision -lLinearMath -lSDL2_mixer
libhydra_network.so: $(NET_O) libhydra_physics.so
	$(CXX) -shared $(NET_O) -o $@ -L. $(RPATH) -lhydra -lhydra_graphics -lhydra_physics -lSDL2_net
libhydra_sound.so: $(SND_O) libhydra_graphics.so
	$(CXX) -shared $(SND_O) -o $@ -L. $(RPATH) -lhydra -lhydra_graphics -lSDL2 -lSDL2_mixer
barcodegame: $(BAR_O) libhydra.so libhydra_graphics.so libhydra_network.so libhydra_physics.so libhydra_sound.so
	$(CXX) -rdynamic $(BAR_O) -o $@ -L. $(RPATH) -lhydra -lhydra_graphics -lhydra_network -lhydra_physics -lhydra_sound -lBulletSoftBody -lBulletDynamics -lBulletCollision -lLinearMath -lSDL2_mixer -lSDL2 -lpthread -lstdc++fs
barcodeserver: $(SRV_O) libhydra.so libhydra_graphics.so libhydra_network.so libhydra_physics.so
	$(CXX) -rdynamic $(SRV_O) -o $@ -L. $(RPATH) -lhydra -lhydra_graphics -lhydra_network -lhydra_physics -lSDL2 -lSDL2_net -lBulletSoftBody -lBulletDynamics -lBulletCollision -lLinearMath -lpthread -lstdc++fs

.PHONY: all
