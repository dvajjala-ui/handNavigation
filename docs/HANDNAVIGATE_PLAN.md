# How the collector gets work

Today the Oracle collector runs its scheduled Pinterest jobs and sends verified source records and files to production Supabase. Its job ends at verified collection.

The planned queue uses the [intake contract](https://github.com/dvajjala-ui/stickerdock-backend/blob/main/contracts/intake.json). The collector claims work, sends pictures with their source and reports the result. The collector supplies the intake token as a request header. The backend owns acceptance rules and storage.

## Switch when ready

1. Verify intake and its token in production.
2. Configure the cloud queue and the intake endpoint on the existing server.
3. Check one job from claim to delivery and confirm the production schedule still produces the expected number of pictures.
4. Remove direct database access from the collector once the intake route is verified.
