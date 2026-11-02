/* A small stand-in for Direct3D Retained Mode, used only by the UFA hook build of bSerene.
 *
 * Windows 11 no longer ships d3drm.dll, and Wine's version is too incomplete for this game
 * (the earlier stage saw the prebuilt Game.exe crash at start). No gameplay state lives in
 * retained mode: positions, health and collision are all in the game's own classes, and the
 * frames only mirror them for drawing. So this header gives the game the same calls, keeps
 * the same scene graph, and draws it with a small software rasteriser only when the adapter
 * asks for a screenshot. Nothing here decides anything the game logic reads back, apart from
 * viewport width, height, field and front, which return constants.
 */
#pragma once
#include <windows.h>
#include <d3dtypes.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <stdio.h>
#include <vector>

#define D3DRM_OK 0
#define D3DRMERR_BADOBJECT            ((HRESULT)0x88760321)
#define D3DRMERR_BADTYPE              ((HRESULT)0x88760322)
#define D3DRMERR_BADALLOC             ((HRESULT)0x88760323)
#define D3DRMERR_FACEUSED             ((HRESULT)0x88760324)
#define D3DRMERR_NOTFOUND             ((HRESULT)0x88760325)
#define D3DRMERR_NOTDONEYET           ((HRESULT)0x88760326)
#define D3DRMERR_FILENOTFOUND         ((HRESULT)0x88760327)
#define D3DRMERR_BADFILE              ((HRESULT)0x88760328)
#define D3DRMERR_BADDEVICE            ((HRESULT)0x88760329)
#define D3DRMERR_BADVALUE             ((HRESULT)0x8876032A)
#define D3DRMERR_BADMAJORVERSION      ((HRESULT)0x8876032B)
#define D3DRMERR_BADMINORVERSION      ((HRESULT)0x8876032C)
#define D3DRMERR_UNABLETOEXECUTE      ((HRESULT)0x8876032D)

enum { D3DRMCOMBINE_REPLACE, D3DRMCOMBINE_BEFORE, D3DRMCOMBINE_AFTER };
enum { D3DRMLIGHT_AMBIENT, D3DRMLIGHT_POINT, D3DRMLIGHT_SPOT, D3DRMLIGHT_DIRECTIONAL, D3DRMLIGHT_PARALLELPOINT };
enum { D3DRMFOG_LINEAR, D3DRMFOG_EXPONENTIAL, D3DRMFOG_EXPONENTIALSQUARED };
#define D3DRMRENDER_FLAT 1
#define D3DRMRENDER_GOURAUD 2
#define D3DRMRENDER_WIREFRAME 4
#define D3DRMTEXTURE_NEAREST 0
#ifndef D3DVAL
#define D3DVAL(x) ((D3DVALUE)(x))
#endif
typedef int D3DRMCOMBINETYPE;
typedef int D3DRMFOGMODE;
typedef int D3DRMLIGHTTYPE;
typedef DWORD D3DRMRENDERQUALITY;
typedef int D3DRMTEXTUREQUALITY;

struct NullRmMat { float m[4][4]; };
inline NullRmMat nrm_identity(){ NullRmMat r; memset(&r,0,sizeof r); r.m[0][0]=r.m[1][1]=r.m[2][2]=r.m[3][3]=1; return r; }
inline NullRmMat nrm_mul(const NullRmMat&a,const NullRmMat&b){ NullRmMat r; for(int i=0;i<4;i++)for(int j=0;j<4;j++){float s=0;for(int k=0;k<4;k++)s+=a.m[i][k]*b.m[k][j];r.m[i][j]=s;} return r; }
/* rigid inverse (rotation plus translation, row vectors) */
inline NullRmMat nrm_inv(const NullRmMat&a){ NullRmMat r=nrm_identity(); for(int i=0;i<3;i++)for(int j=0;j<3;j++)r.m[i][j]=a.m[j][i]; for(int j=0;j<3;j++){float s=0;for(int i=0;i<3;i++)s-=a.m[3][i]*r.m[i][j];r.m[3][j]=s;} return r; }
inline void nrm_apply(const NullRmMat&a,const float*v,float*o){ for(int j=0;j<3;j++)o[j]=v[0]*a.m[0][j]+v[1]*a.m[1][j]+v[2]*a.m[2][j]+a.m[3][j]; }

struct NullRmObject {
    long refs; int kind;
    explicit NullRmObject(int k):refs(1),kind(k){}
    virtual ~NullRmObject(){}
    ULONG AddRef(){ return ++refs; }
    ULONG Release(){ long r=--refs; if(r<=0){ delete this; return 0; } return (ULONG)r; }
};
enum { NRM_FRAME=1, NRM_MESH, NRM_TEXTURE, NRM_LIGHT, NRM_FACE, NRM_FACEARRAY, NRM_OTHER };
typedef NullRmObject* LPDIRECT3DRMVISUAL;

struct NullRmTexture : NullRmObject {
    int w,h; std::vector<unsigned char> rgba; int ox,oy;
    NullRmTexture():NullRmObject(NRM_TEXTURE),w(0),h(0),ox(0),oy(0){}
    HRESULT SetDecalTransparency(BOOL){return 0;}
    HRESULT SetDecalOrigin(LONG x,LONG y){ox=x;oy=y;return 0;}
    HRESULT SetShades(DWORD){return 0;}
    HRESULT SetDecalScale(DWORD){return 0;}
    HRESULT SetDecalSize(D3DVALUE,D3DVALUE){return 0;}
};
typedef NullRmTexture* LPDIRECT3DRMTEXTURE;

struct NullRmFace : NullRmObject {
    float r,g,b; std::vector<int> idx;
    NullRmFace():NullRmObject(NRM_FACE),r(1),g(1),b(1){}
    HRESULT SetColorRGB(D3DVALUE a,D3DVALUE c,D3DVALUE d){r=a;g=c;b=d;return 0;}
    HRESULT SetTexture(LPDIRECT3DRMTEXTURE){return 0;}
};
typedef NullRmFace* LPDIRECT3DRMFACE;

struct NullRmFaceArray : NullRmObject {
    std::vector<NullRmFace*> faces;
    NullRmFaceArray():NullRmObject(NRM_FACEARRAY){}
    ~NullRmFaceArray(){ for(size_t i=0;i<faces.size();i++) faces[i]->Release(); }
    DWORD GetSize(){return (DWORD)faces.size();}
    HRESULT GetElement(DWORD i,LPDIRECT3DRMFACE* f){ if(i>=faces.size()){*f=NULL;return D3DRMERR_BADVALUE;} faces[i]->AddRef(); *f=faces[i]; return 0; }
};
typedef NullRmFaceArray* LPDIRECT3DRMFACEARRAY;

struct NullRmMeshBuilder : NullRmObject {
    std::vector<float> v;            /* xyz triples */
    std::vector<float> vcol;         /* rgb triples, negative r means unset */
    std::vector<NullRmFace*> faces;
    NullRmMeshBuilder():NullRmObject(NRM_MESH){}
    ~NullRmMeshBuilder(){ for(size_t i=0;i<faces.size();i++) faces[i]->Release(); }
    HRESULT AddFaces(DWORD nv,D3DVECTOR* vs,DWORD nn,D3DVECTOR*,DWORD* data,LPDIRECT3DRMFACEARRAY* out){
        int base=(int)(v.size()/3);
        for(DWORD i=0;i<nv;i++){ v.push_back(vs[i].x); v.push_back(vs[i].y); v.push_back(vs[i].z); vcol.push_back(-1); vcol.push_back(-1); vcol.push_back(-1); }
        NullRmFaceArray* fa=out?new NullRmFaceArray():NULL;
        while(*data){ DWORD n=*data++; NullRmFace* f=new NullRmFace();
            for(DWORD i=0;i<n;i++){ f->idx.push_back(base+(int)*data++); if(nn) data++; }
            faces.push_back(f); if(fa){ f->AddRef(); fa->faces.push_back(f);} }
        if(out) *out=fa; return 0; }
    HRESULT GenerateNormals(){return 0;}
    HRESULT SetColorRGB(D3DVALUE r,D3DVALUE g,D3DVALUE b){ for(size_t i=0;i<faces.size();i++) faces[i]->SetColorRGB(r,g,b); for(size_t i=0;i<vcol.size();i+=3)vcol[i]=-1; return 0; }
    HRESULT SetVertexColorRGB(int i,D3DVALUE r,D3DVALUE g,D3DVALUE b){ vcol[i*3]=r;vcol[i*3+1]=g;vcol[i*3+2]=b; return 0; }
    HRESULT SetVertexColor(int i,D3DCOLOR c){ vcol[i*3]=((c>>16)&255)/255.f;vcol[i*3+1]=((c>>8)&255)/255.f;vcol[i*3+2]=(c&255)/255.f; return 0; }
    HRESULT SetTexture(LPDIRECT3DRMTEXTURE){return 0;}
    HRESULT SetTextureCoordinates(DWORD,D3DVALUE,D3DVALUE){return 0;}
    HRESULT SetTextureTopology(BOOL,BOOL){return 0;}
    HRESULT SetQuality(D3DRMRENDERQUALITY){return 0;}
    HRESULT SetPerspective(BOOL){return 0;}
};
typedef NullRmMeshBuilder* LPDIRECT3DRMMESHBUILDER;

struct NullRmLight : NullRmObject {
    NullRmLight():NullRmObject(NRM_LIGHT){}
    HRESULT SetColorRGB(D3DVALUE,D3DVALUE,D3DVALUE){return 0;}
    HRESULT SetConstantAttenuation(D3DVALUE){return 0;}
    HRESULT SetLinearAttenuation(D3DVALUE){return 0;}
    HRESULT SetQuadraticAttenuation(D3DVALUE){return 0;}
    HRESULT SetRange(D3DVALUE){return 0;}
    HRESULT SetEnableFrame(NullRmObject*){return 0;}
};
typedef NullRmLight* LPDIRECT3DRMLIGHT;

struct NullRmFrame : NullRmObject {
    NullRmFrame* parent; std::vector<NullRmFrame*> kids; std::vector<NullRmObject*> vis; std::vector<NullRmLight*> lights;
    NullRmMat local; float bg[3];
    explicit NullRmFrame(NullRmFrame* p):NullRmObject(NRM_FRAME),parent(NULL),local(nrm_identity()){ bg[0]=bg[1]=bg[2]=0; if(p) p->AddChild(this); }
    ~NullRmFrame(){ for(size_t i=0;i<kids.size();i++){ kids[i]->parent=NULL; kids[i]->Release(); } for(size_t i=0;i<vis.size();i++) vis[i]->Release(); for(size_t i=0;i<lights.size();i++) lights[i]->Release(); }
    NullRmMat World(){ return parent? nrm_mul(local,parent->World()) : local; }
    HRESULT AddChild(NullRmFrame* c){ if(c->parent==this) return 0; c->AddRef(); if(c->parent) c->parent->DeleteChild(c); c->parent=this; kids.push_back(c); return 0; }
    HRESULT DeleteChild(NullRmFrame* c){ for(size_t i=0;i<kids.size();i++) if(kids[i]==c){ kids.erase(kids.begin()+i); c->parent=NULL; c->Release(); return 0; } return D3DRMERR_BADVALUE; }
    HRESULT AddVisual(NullRmObject* o){ o->AddRef(); vis.push_back(o); return 0; }
    HRESULT DeleteVisual(NullRmObject* o){ for(size_t i=0;i<vis.size();i++) if(vis[i]==o){ vis.erase(vis.begin()+i); o->Release(); return 0; } return D3DRMERR_BADVALUE; }
    HRESULT AddLight(NullRmLight* l){ l->AddRef(); lights.push_back(l); return 0; }
    HRESULT DeleteLight(NullRmLight* l){ for(size_t i=0;i<lights.size();i++) if(lights[i]==l){ lights.erase(lights.begin()+i); l->Release(); return 0; } return D3DRMERR_BADVALUE; }
    HRESULT SetPosition(NullRmFrame* ref,D3DVALUE x,D3DVALUE y,D3DVALUE z){
        float in[3]={x,y,z},w[3],l[3]; if(ref){NullRmMat m=ref->World();nrm_apply(m,in,w);}else memcpy(w,in,sizeof w);
        if(parent){NullRmMat m=nrm_inv(parent->World());nrm_apply(m,w,l);}else memcpy(l,w,sizeof l);
        local.m[3][0]=l[0];local.m[3][1]=l[1];local.m[3][2]=l[2]; return 0; }
    HRESULT GetPosition(NullRmFrame* ref,D3DVECTOR* o){
        NullRmMat w=World(); float z[3]={0,0,0},p[3],l[3]; nrm_apply(w,z,p);
        if(ref){NullRmMat m=nrm_inv(ref->World());nrm_apply(m,p,l);}else memcpy(l,p,sizeof l);
        o->x=l[0];o->y=l[1];o->z=l[2]; return 0; }
    HRESULT SetOrientation(NullRmFrame*,D3DVALUE dx,D3DVALUE dy,D3DVALUE dz,D3DVALUE ux,D3DVALUE uy,D3DVALUE uz){
        float d=sqrtf(dx*dx+dy*dy+dz*dz); if(d<1e-6f) return 0; dx/=d;dy/=d;dz/=d;
        float k=ux*dx+uy*dy+uz*dz; ux-=k*dx;uy-=k*dy;uz-=k*dz; float u=sqrtf(ux*ux+uy*uy+uz*uz); if(u<1e-6f) return 0; ux/=u;uy/=u;uz/=u;
        float rx=uy*dz-uz*dy, ry=uz*dx-ux*dz, rz=ux*dy-uy*dx;
        local.m[0][0]=rx;local.m[0][1]=ry;local.m[0][2]=rz; local.m[1][0]=ux;local.m[1][1]=uy;local.m[1][2]=uz; local.m[2][0]=dx;local.m[2][1]=dy;local.m[2][2]=dz; return 0; }
    HRESULT AddRotation(D3DRMCOMBINETYPE t,D3DVALUE x,D3DVALUE y,D3DVALUE z,D3DVALUE th){
        float n=sqrtf(x*x+y*y+z*z); if(n<1e-6f) return 0; x/=n;y/=n;z/=n; float c=cosf(th),s=sinf(th),i=1-c; NullRmMat r=nrm_identity();
        r.m[0][0]=x*x*i+c;   r.m[0][1]=x*y*i+z*s; r.m[0][2]=x*z*i-y*s;
        r.m[1][0]=x*y*i-z*s; r.m[1][1]=y*y*i+c;   r.m[1][2]=y*z*i+x*s;
        r.m[2][0]=x*z*i+y*s; r.m[2][1]=y*z*i-x*s; r.m[2][2]=z*z*i+c;
        local= t==D3DRMCOMBINE_AFTER? nrm_mul(local,r):nrm_mul(r,local); return 0; }
    HRESULT AddTranslation(D3DRMCOMBINETYPE t,D3DVALUE x,D3DVALUE y,D3DVALUE z){ NullRmMat r=nrm_identity(); r.m[3][0]=x;r.m[3][1]=y;r.m[3][2]=z; local= t==D3DRMCOMBINE_AFTER? nrm_mul(local,r):nrm_mul(r,local); return 0; }
    HRESULT SetSceneBackgroundRGB(D3DVALUE r,D3DVALUE g,D3DVALUE b){bg[0]=r;bg[1]=g;bg[2]=b;return 0;}
    HRESULT SetSceneFogEnable(BOOL){return 0;}
    HRESULT SetSceneFogMode(D3DRMFOGMODE){return 0;}
    HRESULT SetSceneFogParams(D3DVALUE,D3DVALUE,D3DVALUE){return 0;}
    HRESULT SetSceneFogColor(D3DCOLOR){return 0;}
    HRESULT Move(D3DVALUE){return 0;}
};
typedef NullRmFrame* LPDIRECT3DRMFRAME;

/* Software capture. Only touched when the hook is taking a screenshot. */
struct NullRmCapture { int w,h; std::vector<float> z; std::vector<unsigned char> rgb; };
extern NullRmCapture* g_nrmCapture;
void NullRmDrawFrame(NullRmFrame* camera,NullRmFrame* f,const NullRmMat& parentWorld);

struct NullRmViewport : NullRmObject {
    float field,back,front; NullRmFrame* cam; int w,h;
    NullRmViewport(NullRmFrame* c,int ww,int hh):NullRmObject(NRM_OTHER),field(.5f),back(100),front(1),cam(c),w(ww),h(hh){}
    HRESULT ForceUpdate(int,int,int,int){return 0;}
    HRESULT Clear(){return 0;}
    HRESULT Render(NullRmFrame* f){ if(g_nrmCapture) NullRmDrawFrame(cam,f,f->parent?f->parent->World():nrm_identity()); return 0; }
    DWORD GetWidth(){return w;} DWORD GetHeight(){return h;}
    HRESULT SetBack(D3DVALUE v){back=v;return 0;} D3DVALUE GetBack(){return back;}
    HRESULT SetFront(D3DVALUE v){front=v;return 0;} D3DVALUE GetFront(){return front;}
    HRESULT SetField(D3DVALUE v){field=v;return 0;} D3DVALUE GetField(){return field;}
};
typedef NullRmViewport* LPDIRECT3DRMVIEWPORT;

struct NullRmDevice : NullRmObject {
    NullRmDevice():NullRmObject(NRM_OTHER){}
    HRESULT Update(){return 0;}
    HRESULT SetBufferCount(DWORD){return 0;}
    HRESULT SetQuality(D3DRMRENDERQUALITY){return 0;}
    HRESULT SetDither(BOOL){return 0;}
    HRESULT SetShades(DWORD){return 0;}
    HRESULT SetTextureQuality(D3DRMTEXTUREQUALITY){return 0;}
    HRESULT QueryInterface(REFIID,void** o){ AddRef(); *o=this; return 0; }
    HRESULT HandlePaint(HDC){return 0;}
    HRESULT HandleActivate(WORD){return 0;}
};
typedef NullRmDevice* LPDIRECT3DRMDEVICE;
typedef NullRmDevice* LPDIRECT3DRMWINDEVICE;
typedef NullRmDevice IDirect3DRMWinDevice;
DEFINE_GUID(IID_IDirect3DRMWinDevice, 0xc5016cc0,0xd273,0x11ce,0xac,0x48,0x00,0x00,0xc0,0x38,0x25,0xa1);

HRESULT NullRmLoadBmp(const char* path,NullRmTexture* t);

struct NullRm : NullRmObject {
    NullRm():NullRmObject(NRM_OTHER){}
    HRESULT CreateFrame(NullRmFrame* p,LPDIRECT3DRMFRAME* o){*o=new NullRmFrame(p);return 0;}
    HRESULT CreateMeshBuilder(LPDIRECT3DRMMESHBUILDER* o){*o=new NullRmMeshBuilder();return 0;}
    HRESULT CreateLightRGB(D3DRMLIGHTTYPE,D3DVALUE,D3DVALUE,D3DVALUE,LPDIRECT3DRMLIGHT* o){*o=new NullRmLight();return 0;}
    HRESULT LoadTexture(const char* f,LPDIRECT3DRMTEXTURE* o){ NullRmTexture* t=new NullRmTexture(); HRESULT r=NullRmLoadBmp(f,t); *o=t; return r; }
    HRESULT CreateDeviceFromD3D(void*,void*,LPDIRECT3DRMDEVICE* o){*o=new NullRmDevice();return 0;}
    HRESULT CreateDeviceFromClipper(void*,void*,int,int,LPDIRECT3DRMDEVICE* o){*o=new NullRmDevice();return 0;}
    HRESULT SetDefaultTextureShades(DWORD){return 0;}
    HRESULT SetDefaultTextureColors(DWORD){return 0;}
    HRESULT CreateViewport(LPDIRECT3DRMDEVICE,LPDIRECT3DRMFRAME c,DWORD,DWORD,DWORD w,DWORD h,LPDIRECT3DRMVIEWPORT* o){*o=new NullRmViewport(c,w,h);return 0;}
};
typedef NullRm* LPDIRECT3DRM;
inline HRESULT Direct3DRMCreate(LPDIRECT3DRM* o){*o=new NullRm();return 0;}
