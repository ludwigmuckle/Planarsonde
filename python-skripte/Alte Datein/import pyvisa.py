import pyvisa

rm = pyvisa.ResourceManager('@Py')
print(rm.list_resources())