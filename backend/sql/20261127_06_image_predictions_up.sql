-- Image-level A28 predictions; existing memory-level analysis is untouched.
CREATE TABLE public.image_predictions (
 image_id uuid PRIMARY KEY REFERENCES public.memory_images(id) ON DELETE CASCADE,
 prediction jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK (prediction->>'emotion' IN ('anger','shame','joy','disgust','sadness','surprise','fear')),
 CHECK (prediction->>'model_version'='A22'),
 CHECK ((prediction->>'confidence')::double precision BETWEEN 0 AND 1),
 CHECK (prediction ?& ARRAY['emotion','confidence','probabilities','model_version'])
);
CREATE TABLE public.image_prediction_feedback (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 image_id uuid NOT NULL REFERENCES public.image_predictions(image_id) ON DELETE CASCADE,
 emotion text NOT NULL CHECK (emotion IN ('anger','shame','joy','disgust','sadness','surprise','fear')),
 user_id uuid NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id),
 created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.image_predictions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.image_predictions FORCE ROW LEVEL SECURITY;
ALTER TABLE public.image_prediction_feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.image_prediction_feedback FORCE ROW LEVEL SECURITY;
CREATE POLICY image_predictions_owner ON public.image_predictions FOR ALL TO app_runtime
 USING (EXISTS (SELECT 1 FROM public.memory_images i JOIN public.memories m ON m.id=i.memory_id WHERE i.id=image_id AND m.user_id=auth.uid()))
 WITH CHECK (EXISTS (SELECT 1 FROM public.memory_images i JOIN public.memories m ON m.id=i.memory_id WHERE i.id=image_id AND m.user_id=auth.uid()));
CREATE POLICY image_prediction_feedback_owner ON public.image_prediction_feedback FOR ALL TO app_runtime
 USING (user_id=auth.uid() AND EXISTS (SELECT 1 FROM public.memory_images i JOIN public.memories m ON m.id=i.memory_id WHERE i.id=image_id AND m.user_id=auth.uid()))
 WITH CHECK (user_id=auth.uid() AND EXISTS (SELECT 1 FROM public.memory_images i JOIN public.memories m ON m.id=i.memory_id WHERE i.id=image_id AND m.user_id=auth.uid()));
REVOKE ALL ON public.image_predictions,public.image_prediction_feedback FROM PUBLIC,anon,authenticated,app_runtime;
GRANT SELECT,INSERT ON public.image_predictions,public.image_prediction_feedback TO app_runtime;
