# Going live: a note for Slot's owner

### **What it does.**
Customers ask your WhatsApp assistant what phones and laptops you have at their budget. If nothing fits, it sets up a watch, for example "MacBook Air M2 under ₦850k", and emails them the moment a matching device is in stock at that price. They can check or cancel in chat, or cancel from any email. Your staff stop answering "anything new?"

### **What it doesn't do.**
It doesn't take payment, place orders, hold devices or arrange delivery. Buying still goes through your team.

**Before going live, these must be true:**
- **Stock is real and current.** Today staff edit it by hand. Either someone owns that, or we connect your stock system.
- **Your WhatsApp number is connected** to the assistant.
- **Email is set up properly:** live keys and a verified sending address on your own domain.
- **The system is switched to production settings** (debug mode off, secret keys set) and runs on a proper job queue, so alerts aren't lost if the server restarts.
- **A named person is alerted** when emails keep failing or the service goes down.
- **Privacy is agreed:** we store customer emails and what they're watching for. Decide how long to keep them and tell customers.

### **When something fails.**
There are no payments, so the main failure is an alert email that doesn't send. The system retries automatically, up to 5 attempts, while the device is still in stock at the customer's price. After that your named person should follow up.
