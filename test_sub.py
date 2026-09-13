import valkey
import time

r = valkey.Valkey(host='localhost', port=6379, db=0, password='25fac5c6f53ce29324bf08855d335a61c204754436a4511843785987d6bc6279')
p = r.pubsub()
p.subscribe('hivemq.telemetry.events')
print("Listening...")
for message in p.listen():
    if message['type'] == 'message':
        print(message['data'])
        break
