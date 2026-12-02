verificar que existan tablas:\dt
verificar tabal : \d nombre de tabla , en este caso publi.cita_core
hacer consultas:
SELECT * FROM public.paciente LIMIT 10;

SELECT * FROM public.doctor LIMIT 10;

SELECT * FROM public.departamento LIMIT 10;

Ejemplo insercion:

INSERT INTO public.cita_core
(id_cita, fecha, estado, id_paciente, id_doctor, id_departamento)
VALUES
(1, '2026-12-02', 'Pendiente', 1, 1, 1);

Insertar varias citas:
INSERT INTO public.cita_core
(id_cita, fecha, estado, id_paciente, id_doctor, id_departamento)
VALUES
(2, '2026-12-03', 'Confirmada', 1, 1, 1),
(3, '2026-12-04', 'Pendiente', 2, 1, 1),
(4, '2026-12-05', 'Completada', 1, 2, 2),
(5, '2026-12-06', 'Cancelada', 2, 2, 2);

conusltar las insertada:
SELECT * 
FROM public.cita_core
ORDER BY id_cita;


comprara entre nodos:
SELECT * FROM public.cita_core;
