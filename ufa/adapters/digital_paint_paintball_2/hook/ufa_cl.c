/* Client side half of the UFA hook. client.h and server.h cannot share a translation unit. */
#ifdef UFA_HOOK
#include "../client/client.h"

extern int ufa_active;
extern int ufa_have_action, ufa_forward, ufa_side, ufa_up, ufa_buttons;

void UFA_OverrideCmd (usercmd_t *cmd)
{
	if (!ufa_active || !ufa_have_action)
		return;
	cmd->forwardmove = ufa_forward;
	cmd->sidemove = ufa_side;
	cmd->upmove = ufa_up;
	cmd->buttons = ufa_buttons;
}

void UFA_AddView (float dyaw, float dpitch)
{
	cl.viewangles[YAW] += dyaw;
	cl.viewangles[PITCH] += dpitch;
}

void UFA_ClearView (void) { VectorClear(cl.viewangles); }
int  UFA_ClsState (void) { return (int)cls.state; }
int  UFA_ClActive (void) { return cls.state == ca_active && cl.refresh_prepped; }
void UFA_DrawFrame (void) { SCR_UpdateScreen(); }

/* client/demo_events.c is Windows only (CreateFileA) and only feeds the demo timeline display. */
void DemoEvents_Parse (const char *path, DemoEventData *out) { (void)path; (void)out; }
void DemoEvents_Clear (DemoEventData *out) { (void)out; }
#endif
