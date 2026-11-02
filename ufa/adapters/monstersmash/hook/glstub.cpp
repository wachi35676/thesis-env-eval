// No-op OpenGL for the headless binary. The render path still executes (enemy bounding
// boxes, pickups and animation clocks live in it); only the GL calls are empty.
#include <GL/gl.h>
#include <GL/glu.h>
#define V extern "C" void
V glClear(GLbitfield){} V glLoadIdentity(){} V glEnable(GLenum){} V glDisable(GLenum){} V glBlendFunc(GLenum,GLenum){}
V glColor3f(GLfloat,GLfloat,GLfloat){} V glColor3ub(GLubyte,GLubyte,GLubyte){} V glBindTexture(GLenum,GLuint){}
V glBegin(GLenum){} V glEnd(){} V glTexCoord2f(GLfloat,GLfloat){} V glVertex2f(GLfloat,GLfloat){} V glVertex3f(GLfloat,GLfloat,GLfloat){}
V glVertex3fv(const GLfloat*){} V glNormal3fv(const GLfloat*){} V glPushMatrix(){} V glPopMatrix(){} V glMatrixMode(GLenum){}
V glTranslatef(GLfloat,GLfloat,GLfloat){} V glRotatef(GLfloat,GLfloat,GLfloat,GLfloat){}
V glOrtho(GLdouble,GLdouble,GLdouble,GLdouble,GLdouble,GLdouble){}
V glCullFace(GLenum){} V glFrontFace(GLenum){} V glAlphaFunc(GLenum,GLclampf){} V glPushAttrib(GLbitfield){} V glPopAttrib(){}
V glViewport(GLint,GLint,GLsizei,GLsizei){} V glRasterPos2f(GLfloat,GLfloat){} V glListBase(GLuint){}
V glCallLists(GLsizei,GLenum,const GLvoid*){}
V glDeleteLists(GLuint,GLsizei){} extern "C" GLuint glGenLists(GLsizei){return 1;}
V glTexParameteri(GLenum,GLenum,GLint){} V glTexEnvf(GLenum,GLenum,GLfloat){}
V glTexImage2D(GLenum,GLint,GLint,GLsizei,GLsizei,GLint,GLenum,GLenum,const GLvoid*){}
V glPixelStorei(GLenum,GLint){} V glGenTextures(GLsizei n,GLuint*t){for(int i=0;i<n;i++)t[i]=1;}
V glDeleteTextures(GLsizei,const GLuint*){}
V glReadPixels(GLint,GLint,GLsizei,GLsizei,GLenum,GLenum,GLvoid*){}
V glEnableClientState(GLenum){} V glVertexPointer(GLint,GLenum,GLsizei,const GLvoid*){}
V glTexCoordPointer(GLint,GLenum,GLsizei,const GLvoid*){}
V glDrawElements(GLenum,GLsizei,GLenum,const GLvoid*){}
V glGetIntegerv(GLenum,GLint*p){p[0]=0;p[1]=0;p[2]=800;p[3]=600;}
V glGetFloatv(GLenum,GLfloat*p){for(int i=0;i<16;i++)p[i]=0;}
V gluPerspective(GLdouble,GLdouble,GLdouble,GLdouble){}
V gluLookAt(GLdouble,GLdouble,GLdouble,GLdouble,GLdouble,GLdouble,GLdouble,GLdouble,GLdouble){}
extern "C" GLint gluBuild2DMipmaps(GLenum,GLint,GLsizei,GLsizei,GLenum,GLenum,const void*){return 0;}
// Skip JPEG and TGA decoding: the ids are never read by game logic, and the render binary proves it.
extern "C" bool __wrap__Z13CreateTextureRjPc(unsigned int *t, char *) { *t = 1; return true; }
static void noop_tex(GLenum) {}
extern "C" void *ufa_gl_proc(const char *) { return (void *)noop_tex; }
extern "C" void *ufa_gl_context(int, int) { return (void *)1; }
extern "C" void ufa_gl_viewport(int, int) {}
extern "C" int ufa_gl_dump(const char *, int, int) { return 0; }
