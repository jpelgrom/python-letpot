# python-letpot

Asynchronous Python client for interacting with LetPot hydroponic gardens and watering systems via the manufacturer's cloud. You can listen for status updates (push) and change device settings.

The following models should be supported, although only LPH-AIR is tested:

 - Hydroponic gardens
   - LPH-AIR (LPH21/LPH22)
   - LPH-Elite (LCH10)
   - LPH-MAX (LPH60-LPH65)
   - LPH-MINI (LPH11/LPH39)
   - LPH-PRO (IGS01)
   - LPH-SE (LPH27/LPH31/LPH32/LPH37)
 - Grow lights
   - LPL (LPL69)
 - Watering systems
   - DI-2/DI-3 (Automatic Watering System 2.0) (ISE05/ISE06)

## Example usage

```python
import aiohttp
import asyncio

from letpot.client import LetPotClient
from letpot.deviceclient import LetPotDeviceClient


async def main():
    async with aiohttp.ClientSession() as session:
        client = LetPotClient(session)

        auth = await client.login("email@example.com", "password")
        # store auth for future use, and use in constructor

        devices = await client.get_devices()
        print(devices)

        device_client = LetPotDeviceClient(auth)
        device_serial = devices[0].serial_number
        await device_client.subscribe(device_serial, lambda status: print(status))
        await device_client.request_status_update(device_serial)
        
        # do work, and finally
        device_client.unsubscribe(device_serial)


asyncio.run(main())
```

---

This library avoids substantial generative AI use, to keep it fun and for a sustainable future 🌱