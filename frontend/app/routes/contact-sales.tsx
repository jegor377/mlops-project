import { useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../context/auth";
import { submitContactSales } from "../lib/api/billing";

type Stage = "form" | "submitted";

type FormData = {
  name: string;
  email: string;
  company: string;
  message: string;
};

type FormErrors = Partial<Record<keyof FormData, string>>;

export default function ContactSalesPage() {
  const { user, loading: authLoading } = useAuth();
  const [formData, setFormData] = useState<FormData>({
    name: "",
    email: user?.email ?? "",
    company: "",
    message: "",
  });
  const [errors, setErrors] = useState<FormErrors>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>("form");

  // Update email when user data loads
  if (user?.email && formData.email !== user.email) {
    setFormData((prev) => ({ ...prev, email: user.email }));
  }

  const validateForm = (): boolean => {
    const newErrors: FormErrors = {};

    if (!formData.name.trim()) {
      newErrors.name = "Name is required";
    }
    if (!formData.email.trim()) {
      newErrors.email = "Email is required";
    } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(formData.email)) {
      newErrors.email = "Please enter a valid email address";
    }
    if (!formData.company.trim()) {
      newErrors.company = "Company is required";
    }
    if (!formData.message.trim()) {
      newErrors.message = "Message is required";
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleChange = (
    e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>
  ) => {
    const { name, value } = e.target;
    setFormData((prev) => ({
      ...prev,
      [name]: value,
    }));
    // Clear error for this field when user starts typing
    if (errors[name as keyof FormData]) {
      setErrors((prev) => ({
        ...prev,
        [name]: undefined,
      }));
    }
  };

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setError(null);

    if (!validateForm()) {
      return;
    }

    setLoading(true);

    try {
      await submitContactSales(formData);
      setStage("submitted");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Something went wrong. Please try again."
      );
    } finally {
      setLoading(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <div className="text-gray-600">Loading...</div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50 px-4 py-8 sm:px-6">
      <div className="w-full max-w-2xl bg-white border border-gray-100 rounded-2xl shadow-xl shadow-gray-200/60 p-6 sm:p-8 mt-16">
        {/* Logo */}
        <div className="flex items-center gap-2 mb-5 sm:mb-6 justify-center">
          <div className="w-7 h-7 sm:w-8 sm:h-8 bg-black rounded-lg flex items-center justify-center">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="white">
              <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
            </svg>
          </div>
          <span className="font-semibold text-base sm:text-lg tracking-tight">
            Volta
          </span>
        </div>

        {stage === "form" ? (
          <>
            {/* Heading */}
            <div className="text-center mb-6 sm:mb-8">
              <h1 className="text-2xl sm:text-3xl font-semibold text-gray-900">
                Enterprise Plan
              </h1>
              <p className="text-sm sm:text-base text-gray-500 mt-2 leading-relaxed">
                Get in touch with our sales team to discuss custom pricing,
                dedicated support, and advanced features tailored to your needs.
              </p>
            </div>

            {/* Error banner */}
            {error && (
              <div className="mb-5 px-3 py-2.5 bg-red-50 border border-red-200 rounded-lg flex items-start gap-2 text-sm text-red-700">
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="mt-0.5 flex-shrink-0"
                >
                  <circle cx="12" cy="12" r="10" />
                  <line x1="12" y1="8" x2="12" y2="12" />
                  <line x1="12" y1="16" x2="12.01" y2="16" />
                </svg>
                <div>{error}</div>
              </div>
            )}

            {/* Form */}
            <form onSubmit={handleSubmit} className="space-y-4 sm:space-y-5">
              {/* Name */}
              <div>
                <label htmlFor="name" className="text-xs text-gray-500 font-medium">
                  Full Name
                </label>
                <input
                  id="name"
                  type="text"
                  name="name"
                  value={formData.name}
                  onChange={handleChange}
                  disabled={loading}
                  className={`mt-1.5 w-full px-3 py-2.5 text-sm border rounded-lg focus:outline-none focus:ring-2 focus:ring-black/80 focus:border-black transition disabled:opacity-50 ${
                    errors.name ? "border-red-200 bg-red-50" : "border-gray-200"
                  }`}
                  placeholder="Alice Johnson"
                />
                {errors.name && (
                  <p className="text-xs text-red-600 mt-1">{errors.name}</p>
                )}
              </div>

              {/* Email */}
              <div>
                <label htmlFor="email" className="text-xs text-gray-500 font-medium">
                  Email
                </label>
                <input
                  id="email"
                  type="email"
                  name="email"
                  value={formData.email}
                  onChange={handleChange}
                  disabled={loading}
                  className={`mt-1.5 w-full px-3 py-2.5 text-sm border rounded-lg focus:outline-none focus:ring-2 focus:ring-black/80 focus:border-black transition disabled:opacity-50 ${
                    errors.email ? "border-red-200 bg-red-50" : "border-gray-200"
                  }`}
                  placeholder="alice@example.com"
                />
                {errors.email && (
                  <p className="text-xs text-red-600 mt-1">{errors.email}</p>
                )}
              </div>

              {/* Company */}
              <div>
                <label htmlFor="company" className="text-xs text-gray-500 font-medium">
                  Company
                </label>
                <input
                  id="company"
                  type="text"
                  name="company"
                  value={formData.company}
                  onChange={handleChange}
                  disabled={loading}
                  className={`mt-1.5 w-full px-3 py-2.5 text-sm border rounded-lg focus:outline-none focus:ring-2 focus:ring-black/80 focus:border-black transition disabled:opacity-50 ${
                    errors.company ? "border-red-200 bg-red-50" : "border-gray-200"
                  }`}
                  placeholder="Acme Corp"
                />
                {errors.company && (
                  <p className="text-xs text-red-600 mt-1">{errors.company}</p>
                )}
              </div>

              {/* Message */}
              <div>
                <label htmlFor="message" className="text-xs text-gray-500 font-medium">
                  Message
                </label>
                <textarea
                  id="message"
                  name="message"
                  value={formData.message}
                  onChange={handleChange}
                  disabled={loading}
                  rows={5}
                  className={`mt-1.5 w-full px-3 py-2.5 text-sm border rounded-lg focus:outline-none focus:ring-2 focus:ring-black/80 focus:border-black transition disabled:opacity-50 resize-none ${
                    errors.message ? "border-red-200 bg-red-50" : "border-gray-200"
                  }`}
                  placeholder="Tell us about your use case and requirements..."
                />
                {errors.message && (
                  <p className="text-xs text-red-600 mt-1">{errors.message}</p>
                )}
              </div>

              {/* Submit Button */}
              <div className="pt-2 sm:pt-3">
                <button
                  type="submit"
                  disabled={loading}
                  className="w-full bg-black text-white text-sm font-medium py-2.5 sm:py-3 rounded-lg hover:bg-gray-800 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {loading ? "Sending…" : "Send Inquiry"}
                </button>
              </div>
            </form>
          </>
        ) : (
          <>
            {/* Success state */}
            <div className="text-center">
              {/* Success icon */}
              <div className="flex justify-center mb-5">
                <div className="w-14 h-14 bg-green-50 border border-green-200 rounded-xl flex items-center justify-center">
                  <svg
                    width="24"
                    height="24"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="text-green-600"
                  >
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                </div>
              </div>

              <h2 className="text-2xl sm:text-3xl font-semibold text-gray-900">
                Thank you!
              </h2>
              <p className="text-sm sm:text-base text-gray-600 mt-3 leading-relaxed">
                We've received your inquiry and will review it shortly. Our sales
                team will be in touch within{" "}
                <span className="font-semibold">2 business days</span>.
              </p>

              <div className="mt-6 p-4 bg-blue-50 border border-blue-200 rounded-lg">
                <p className="text-xs sm:text-sm text-blue-900">
                  <span className="font-semibold">What to expect:</span> We'll reach out
                  to discuss your requirements, provide a custom quote, and answer any
                  questions about our Enterprise plan.
                </p>
              </div>
            </div>
          </>
        )}

        {/* Footer */}
        <p className="text-xs text-gray-400 text-center mt-7 sm:mt-8">
          Want to explore other plans?{" "}
          <Link to="/dashboard?tab=billing" className="text-gray-600 hover:text-gray-900">
            Go to Billing
          </Link>
        </p>
      </div>
    </div>
  );
}
