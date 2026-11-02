// UFA T1 hook for Enemy Lines 3 (uid N0000). Applied only to the working copy
// D:\fps-slr\adapters\work\N0000\src by hook/apply.sh, never to the pristine tree.
// Everything here is inert unless the environment variable UFA_HOOK_PORT is set:
// ufa_hook_enabled() is false and ufa_event() returns immediately.
#ifndef __el3_ufa_hook_h
#define __el3_ufa_hook_h

#include "SDL.h"

namespace el3 {

class Entity;

bool ufa_hook_enabled();
int ufa_hook_main(SDL_Surface *screen);
void ufa_event(const char *type, int amount, const char *detail, Entity *target);

} // namespace

#endif
