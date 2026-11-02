// ufa_enet_time.cpp: a virtual clock for ENet, linked into both the Inexor client and server.
// libenet calls enet_time_get() through the PLT, so these definitions in the executable replace
// the library's. Disarmed they forward to the library (RTLD_NEXT), so nothing changes when the
// hook is off. Armed, ENet's timers (retransmit, ping, throttle, and the server's own 33 ms send
// throttle in server::sendpackets) run on game time, not on the wall clock.
#include <dlfcn.h>
#include <enet/enet.h>

bool ufa_time_armed = false;
enet_uint32 ufa_vt = 0;

extern "C" enet_uint32 enet_time_get(void)
{
    if(ufa_time_armed) return ufa_vt;
    typedef enet_uint32 (*fn)(void);
    static fn real = (fn)dlsym(RTLD_NEXT, "enet_time_get");
    return real ? real() : 0;
}

extern "C" void enet_time_set(enet_uint32 t)
{
    if(ufa_time_armed) { ufa_vt = t; return; }
    typedef void (*fn)(enet_uint32);
    static fn real = (fn)dlsym(RTLD_NEXT, "enet_time_set");
    if(real) real(t);
}
