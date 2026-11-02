/* Included by the patched Winmain.cpp after its system headers (UFA build only).
 * Replaces the game's links to the outside world: the keyboard, the wall clock, the
 * message pump and the message boxes. Everything else in the game is the upstream code. */
#pragma once
#define GetAsyncKeyState UfaGetAsyncKeyState
#define timeGetTime      UfaTimeGetTime
#undef  PeekMessage
#define PeekMessage(a,b,c,d,e) 0
#undef  MessageBox
#define MessageBox(h,t,c,f) UfaLogBox(t)
SHORT UfaGetAsyncKeyState(int vk);
DWORD UfaTimeGetTime(void);
int   UfaLogBox(const char* text);
void  UfaPump(void);
int   UfaMain(void);
void  UfaShotFired(int player,double energyAfter);
void  UfaMonsterHit(int shooter,int monsterNumber,double hpBefore,double hpAfter,bool died);
void  UfaMonsterFell(int monsterNumber);
void  UfaPlayerHit(int player,double before,double after,bool direct,int shooter);
void  UfaPickup(int player,int crts,int crls,int iT,int h,int e,int doc);
void  UfaSetShooter(int shooter);
extern double g_ufaTurnRate;
