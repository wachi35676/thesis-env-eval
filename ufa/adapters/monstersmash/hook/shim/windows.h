// Linux platform shim for MonsterSmash. Replaces the Win32 surface the game uses.
// Input, time and the message pump are the T1 hook (see ufa_hook.cpp).
#ifndef UFA_WINDOWS_H
#define UFA_WINDOWS_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <math.h>
#include <stdint.h>
typedef void *HWND, *HDC, *HGLRC, *HINSTANCE, *HFONT, *HGDIOBJ, *HBRUSH, *HICON, *HCURSOR;
typedef int32_t LONG; typedef uint32_t DWORD; typedef uint16_t WORD; typedef unsigned int UINT;
typedef unsigned char BYTE; typedef unsigned char byte; typedef int BOOL;
typedef uintptr_t WPARAM; typedef intptr_t LPARAM; typedef intptr_t LRESULT;
typedef char *LPSTR, *PSTR; typedef const char *LPCSTR;
#ifndef TRUE
#define TRUE 1
#define FALSE 0
#endif
#define CALLBACK
#define WINAPI
#ifndef APIENTRY
#define APIENTRY
#endif
#define MAX_PATH 260
typedef struct { LONG left, top, right, bottom; } RECT;
typedef struct { LONG x, y; } POINT;
typedef struct { HWND hwnd; UINT message; WPARAM wParam; LPARAM lParam; DWORD time; POINT pt; } MSG;
typedef struct { int x; } PAINTSTRUCT;
typedef LRESULT (*WNDPROC)(HWND, UINT, WPARAM, LPARAM);
typedef struct { UINT style; WNDPROC lpfnWndProc; HINSTANCE hInstance; HICON hIcon; HCURSOR hCursor;
                 HBRUSH hbrBackground; LPCSTR lpszClassName; } WNDCLASS;
typedef struct { DWORD dmPelsWidth, dmPelsHeight, dmDisplayFrequency, dmFields; } DEVMODE;
typedef struct { WORD nSize, nVersion; DWORD dwFlags; BYTE iPixelType, cColorBits, cDepthBits, cAccumBits, cStencilBits;
                 DWORD dwLayerMask; } PIXELFORMATDESCRIPTOR;
#define WM_SIZE 5
#define WM_PAINT 15
#define WM_CLOSE 16
#define WM_QUIT 18
#define WM_KEYDOWN 256
#define WM_LBUTTONDOWN 513
#define VK_ESCAPE 27
#define VK_SPACE 32
#define VK_LEFT 37
#define VK_UP 38
#define VK_RIGHT 39
#define VK_DOWN 40
#define VK_F12 123
#define VK_ADD 107
#define VK_SUBTRACT 109
#define VK_MULTIPLY 106
#define PM_REMOVE 1
#define MB_OK 0
#define MB_YESNO 4
#define MB_ICONQUESTION 32
#define IDNO 7
#define WS_POPUP 1
#define WS_CLIPSIBLINGS 2
#define WS_CLIPCHILDREN 4
#define WS_OVERLAPPEDWINDOW 8
#define CS_HREDRAW 1
#define CS_VREDRAW 2
#define SW_SHOWNORMAL 1
#define COLOR_WINDOW 5
#define ENUM_CURRENT_SETTINGS 0
#define CDS_FULLSCREEN 4
#define DISP_CHANGE_SUCCESSFUL 0
#define DM_BITSPERPEL 1
#define DM_PELSWIDTH 2
#define DM_PELSHEIGHT 4
#define DM_DISPLAYFREQUENCY 8
#define PFD_DRAW_TO_WINDOW 1
#define PFD_SUPPORT_OPENGL 2
#define PFD_DOUBLEBUFFER 4
#define PFD_MAIN_PLANE 0
#define PFD_TYPE_RGBA 0
#define ANSI_CHARSET 0
#define OUT_TT_PRECIS 4
#define CLIP_DEFAULT_PRECIS 0
#define ANTIALIASED_QUALITY 4
#define FF_DONTCARE 0
#define DEFAULT_PITCH 0
#define MAKEINTRESOURCE(x) ((LPCSTR)(uintptr_t)(x))
#define LOWORD(l) ((WORD)(l))
#define HIWORD(l) ((WORD)(((DWORD)(l) >> 16) & 0xffff))

// hook-provided (ufa_hook.cpp)
DWORD timeGetTime(void);
DWORD GetTickCount(void);
short GetKeyState(int vk);
BOOL GetCursorPos(POINT *p);
BOOL SetCursorPos(int x, int y);
BOOL PeekMessage(MSG *m, HWND h, UINT a, UINT b, UINT c);
LRESULT DispatchMessage(const MSG *m);
BOOL GetClientRect(HWND, RECT *r);
HGLRC wglCreateContext(HDC);
BOOL wglMakeCurrent(HDC, HGLRC);
void *wglGetProcAddress(const char *);

static inline BOOL TranslateMessage(const MSG *) { return 1; }
static inline int MessageBox(HWND, const char *t, const char *c, UINT) { fprintf(stderr, "MessageBox: %s: %s\n", c, t); return 1; }
static inline void PostQuitMessage(int) {}
static inline HWND SetFocus(HWND) { return 0; }
static inline HCURSOR LoadCursor(HINSTANCE, LPCSTR) { return 0; }
static inline HICON LoadIcon(HINSTANCE, LPCSTR) { return 0; }
static inline HCURSOR SetCursor(HCURSOR) { return 0; }
static inline int ShowCursor(BOOL) { return 0; }
static inline BOOL BeginPaint(HWND, PAINTSTRUCT *) { return 1; }
static inline BOOL EndPaint(HWND, PAINTSTRUCT *) { return 1; }
static inline LRESULT DefWindowProc(HWND, UINT, WPARAM, LPARAM) { return 0; }
static inline BOOL EnumDisplaySettings(void *, int, DEVMODE *) { return 1; }
static inline int ChangeDisplaySettings(DEVMODE *, int) { return 0; }
static inline int RegisterClass(WNDCLASS *) { return 1; }
static inline BOOL UnregisterClass(LPCSTR, HINSTANCE) { return 1; }
static inline BOOL AdjustWindowRect(RECT *, DWORD, BOOL) { return 1; }
static inline HWND CreateWindow(LPCSTR, LPCSTR, DWORD, int, int, int, int, void *, void *, HINSTANCE, void *) { return (HWND)1; }
static inline BOOL ShowWindow(HWND, int) { return 1; }
static inline BOOL UpdateWindow(HWND) { return 1; }
static inline HDC GetDC(HWND) { return (HDC)1; }
static inline int ReleaseDC(HWND, HDC) { return 1; }
static inline int ChoosePixelFormat(HDC, PIXELFORMATDESCRIPTOR *) { return 1; }
static inline BOOL SetPixelFormat(HDC, int, PIXELFORMATDESCRIPTOR *) { return 1; }
static inline BOOL wglDeleteContext(HGLRC) { return 1; }
static inline BOOL SwapBuffers(HDC) { return 1; }
static inline BOOL wglUseFontBitmaps(HDC, int, int, unsigned) { return 1; } // HUD digits are not drawn off-screen
static inline HFONT CreateFont(int,int,int,int,int,int,int,int,int,int,int,int,int,LPCSTR) { return 0; }
static inline HGDIOBJ SelectObject(HDC, HGDIOBJ) { return 0; }
static inline BOOL DeleteObject(HGDIOBJ) { return 1; }
static inline DWORD GetCurrentDirectory(DWORD, char *b) { strcpy(b, "."); return 1; }
#endif
