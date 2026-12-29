# Connect Gmail

You create your own private Google app. Only your Google account can use it, and it can only read email.

1. Open <https://console.cloud.google.com/auth/overview/personal>, signed in with the **same Gmail
   account that receives your bills**.
2. Under "Personal mode project", keep the default or choose "Create a new project".
3. For "Application type", choose **Desktop app**.
4. Leave "Use this client for an AI-powered agent" unticked. Accept the terms and click **Continue**.
5. In the "OAuth client created" box, click **Download JSON**. Google shows the secret only once.
6. Open <https://console.cloud.google.com/apis/enableflow;apiid=gmail.googleapis.com>, check that the
   **same project** is selected, and enable the Gmail API.
7. In the project folder, run this with your file's name:

   ```sh
   uv run card-bills gmail-connect ~/Downloads/client_secret_XXXX.json
   ```

8. Your browser opens. Choose the same account and allow read-only access.

The command prints only counts, never addresses or email content. The login is saved in your keychain,
so you can delete the downloaded file once it works, or keep it somewhere private to sign in again later.

To test the login again: `uv run card-bills gmail-check`

To remove access: <https://myaccount.google.com/permissions>
