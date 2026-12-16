# pip install pyserial
import serial

# Configuração típica da saída RS232 do TM-947SD (confira no seu manual)
with serial.Serial("COM3", baudrate=9600, bytesize=8,
                   parity="N", stopbits=1, timeout=2) as s:
    print("Ouvindo COM3... (Ctrl+C para parar)")
    while True:
        dados = s.read(64)
        if dados:
            print(len(dados), "bytes:", dados)
            print("hex:", dados.hex(" "))
        else:
            print("nada recebido")