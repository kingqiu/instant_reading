"""Optional platform passkey recovery for the already selected private phone."""
import secrets
from collections import deque

from transport import Refusal, require


class Passkeys:
    """One verifier per validated TLS relay. All challenges die with the relay."""
    def __init__(self, host):
        self.jobs = {}
        self.starts = deque()
        self.supported = False
        try:
            from fido2.server import Fido2Server, reject_cross_origin
            from fido2.webauthn import PublicKeyCredentialRpEntity
        except ImportError:
            return
        rp = PublicKeyCredentialRpEntity(id=host.split(":")[0], name="轻阅")
        self.server = Fido2Server(rp, timeout=90000, allowed_algorithms=[-7],
                                  verify_origin=lambda value: value == "https://" + host,
                                  verify_top_origin=reject_cross_origin)
        self.supported = True

    def clear(self):
        self.jobs.clear()

    @staticmethod
    def enrolled(records):
        from fido2.webauthn import AttestedCredentialData
        from fido2.utils import websafe_decode
        return {uid:AttestedCredentialData(websafe_decode(r["key"]))
                for uid, r in records.items() if r["key"]}

    def begin(self, records, now, uid=None):
        require(self.supported, 409, "unavailable")
        from fido2.webauthn import (AuthenticatorAttachment, PublicKeyCredentialUserEntity,
                                    ResidentKeyRequirement, UserVerificationRequirement)
        self.jobs = {k:v for k,v in self.jobs.items() if 0 <= now - v[0] < 90}
        while self.starts and self.starts[0] <= now - 60:
            self.starts.popleft()
        require(len(self.starts) < 12 and len(self.jobs) < 20, 429, "limit")
        self.starts.append(now)
        uv = UserVerificationRequirement.REQUIRED
        if uid:
            user = PublicKeyCredentialUserEntity(id=bytes.fromhex(uid), name="轻阅 " + uid[:6],
                                                 display_name="轻阅移动书架")
            options, state = self.server.register_begin(
                user, credentials=list(self.enrolled(records).values()),
                user_verification=uv, resident_key_requirement=ResidentKeyRequirement.REQUIRED,
                authenticator_attachment=AuthenticatorAttachment.PLATFORM)
        else:
            # A discoverable credential avoids listing any saved browser identities.
            options, state = self.server.authenticate_begin(user_verification=uv)
        ticket = secrets.token_urlsafe(24)
        self.jobs[ticket] = (now, uid, state)
        return dict(ticket=ticket, options=dict(options)["publicKey"])

    def finish(self, args, records, now, uid=None):
        require(self.supported and args.keys() == {"ticket", "response"}
                and type(args["ticket"]) is str and type(args["response"]) is dict)
        job = self.jobs.pop(args["ticket"], None)
        require(job and 0 <= now - job[0] < 90 and job[1] == uid, 409, "stale")
        from fido2.utils import websafe_encode
        from fido2.webauthn import AuthenticationResponse, RegistrationResponse
        try:
            enrolled = self.enrolled(records)
            if uid:
                response = RegistrationResponse.from_dict(args["response"])
                auth = self.server.register_complete(job[2], response)
                key = auth.credential_data
                if (not key or response.raw_id != key.credential_id
                        or any(k.credential_id == key.credential_id for k in enrolled.values())):
                    raise ValueError()
                packed = websafe_encode(bytes(key))
                if len(packed) > 4096:
                    raise ValueError()
                return packed
            response = AuthenticationResponse.from_dict(args["response"])
            key = self.server.authenticate_complete(job[2], list(enrolled.values()), response)
            found = next(k for k,v in enrolled.items() if v.credential_id == key.credential_id)
            if response.response.user_handle != bytes.fromhex(found):
                raise ValueError()
            self.clear()
            return found
        except Exception:
            raise Refusal(409, "verification") from None
