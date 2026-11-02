// Off-screen real rendering for the render binary, through Mesa OSMesa. No X server.
#include <GL/gl.h>
#include <stdio.h>
#include <stdlib.h>
extern "C" {
typedef void *OSMesaContext;
OSMesaContext OSMesaCreateContextExt(GLenum, GLint, GLint, GLint, OSMesaContext);
GLboolean OSMesaMakeCurrent(OSMesaContext, void *, GLenum, GLsizei, GLsizei);
void *OSMesaGetProcAddress(const char *);
}
static unsigned char *fb; static void *ctx;
extern "C" void *ufa_gl_proc(const char *n) { return OSMesaGetProcAddress(n); }
extern "C" void *ufa_gl_context(int w, int h) {
  fb = (unsigned char *)malloc(w * h * 4);
  ctx = OSMesaCreateContextExt(0x1908 /*GL_RGBA*/, 24, 0, 0, 0);
  if (!ctx || !OSMesaMakeCurrent(ctx, fb, GL_UNSIGNED_BYTE, w, h)) { fprintf(stderr, "OSMesa failed\n"); exit(3); }
  return ctx;
}
extern "C" void ufa_gl_viewport(int w, int h) { glViewport(0, 0, w, h); }
extern "C" int ufa_gl_dump(const char *path, int w, int h) {
  glFinish();           // OSMesa renders in worker threads
  FILE *f = fopen(path, "wb"); if (!f) return 1;
  fprintf(f, "P6\n%d %d\n255\n", w, h);
  // OSMesa rows are bottom up
  for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) fwrite(fb + 4 * ((h - 1 - y) * w + x), 1, 3, f);
  fclose(f); return 0;
}
