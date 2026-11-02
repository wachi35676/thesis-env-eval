#ifndef UFA_GLAUX
#define UFA_GLAUX
typedef struct { int sizeX, sizeY; unsigned char *data; } AUX_RGBImageRec;
// The .bmp branch of CreateTexture is never reached: menus are jpg and tga, skins use BMP.cpp.
static inline AUX_RGBImageRec *auxDIBImageLoad(const char *) { return 0; }
#endif
