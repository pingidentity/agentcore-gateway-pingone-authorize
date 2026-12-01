# DaVinci approval flow

The flow PingOne runs when the Gateway interceptor starts a CIBA approval request: it looks the user
up by username (the CIBA `login_hint` carries it) and emails an approve and decline link that shows
the binding message (the approval code, `APR-NNNN`). Walkthrough step 9 imports it.

[`ciba-approval-flow.json`](ciba-approval-flow.json) references six standard connectors by id
(PingOne SSO, Flow Connector, Notifications, Http, Functions, PingOne Authentication), which resolve
in any tenant.

To use it:

1. Create the notification template first (the flow emails its link through one). In
   User Experience > Notification Templates, click +: type General, name `agentcore-demo CIBA`,
   and use `${magicLink}` and `${bindingMessage}` in the subject and body.
2. In DaVinci, import the flow and deploy it (keep Latest Version).
3. Create a DaVinci Application, add a flow policy to it of type PingOne Flow Policy (filter CIBA,
   Latest Version of the flow, Active), and add that policy to the CIBA Approval Service app under
   Policies, DaVinci Policies.
