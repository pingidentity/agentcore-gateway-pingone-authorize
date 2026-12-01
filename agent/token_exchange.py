"""The agent's token exchange: the user's PingOne token -> a Gateway token, via AgentCore Identity.

This is what makes every tool call run as the signed-in user: the minted token names the
user as subject and the agent as actor, and only the Gateway as audience.
"""
import asyncio
import os

import boto3

REGION = os.environ["AWS_DEFAULT_REGION"]
PROVIDER = os.environ["AGENT_OBO_PROVIDER"]
WORKLOAD_NAME = os.environ["WORKLOAD_NAME"]
SCOPE = os.environ["GATEWAY_SCOPE"]

ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"


async def gateway_token(user_token, workload_token):
    """Two boto3 calls into AgentCore Identity turn the user's token into a Gateway token."""
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    # An opaque AgentCore token binding (workload identity, user token); AgentCore unwraps the
    # user token from it as the exchange's subject. Not the actor token: with actorTokenContent
    # NONE no actor token is sent, PingOne derives the actor from client auth alone.
    workload_token = workload_token or (await asyncio.to_thread(
        client.get_workload_access_token_for_jwt, workloadName=WORKLOAD_NAME, userToken=user_token)
    )["workloadAccessToken"]
    return (await asyncio.to_thread(
        client.get_resource_oauth2_token, workloadIdentityToken=workload_token,
        resourceCredentialProviderName=PROVIDER,
        scopes=[SCOPE],
        oauth2Flow="ON_BEHALF_OF_TOKEN_EXCHANGE",
        customParameters={"subject_token_type": ACCESS_TOKEN_TYPE}))["accessToken"]
