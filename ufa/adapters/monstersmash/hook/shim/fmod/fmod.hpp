// FMOD Ex is proprietary and only makes sound. No game logic reads it, so it is a no-op here.
#ifndef UFA_FMOD
#define UFA_FMOD
typedef int FMOD_RESULT;
#define FMOD_INIT_NORMAL 0
#define FMOD_HARDWARE 0
#define FMOD_3D 0
#define FMOD_LOOP_OFF 0
#define FMOD_LOOP_NORMAL 0
#define FMOD_CHANNEL_FREE 0
namespace FMOD {
struct Sound { int setMode(int) { return 0; } int release() { return 0; } };
struct Channel {
  int setVolume(float) { return 0; }
  int setPaused(bool) { return 0; }
  int getMute(bool *m) { *m = false; return 0; }
  int setMute(bool) { return 0; }
};
struct System {
  int init(int, int, void *) { return 0; }
  int createSound(const char *, int, void *, Sound **s) { *s = 0; return 0; }
  int createStream(const char *, int, void *, Sound **s) { *s = 0; return 0; }
  int playSound(int, Sound *, bool, Channel **c) { *c = 0; return 0; }
  int close() { return 0; }
  int release() { return 0; }
};
static inline int System_Create(System **s) { *s = 0; return 0; }
}
#endif
